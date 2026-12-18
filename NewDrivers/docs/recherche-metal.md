# Recherche — Metal et driver GPU pour Intel GT1 (Celeron 1000M)

Date : 2026-12-18. Aucun push associé : document de travail local.

## Verdict court

Metal sur le GT1 `0x0156` n'est pas impossible au sens physique — le GPU
sait exécuter des shaders Gen7, et la communauté a déjà écrit des drivers
Metal tiers complets pour d'autres GPU. Mais ce n'est pas un patch : c'est
un driver GPU entier en deux moitiés (kernel + plugin utilisateur), avec
compilateur de shaders. L'ordre réaliste reste celui du README :

1. framebuffer propre via spoof Capri ;
2. accélération partielle en faisant matcher les drivers HD 4000 restaurés
   par OCLP (GL/MTL legacy 3802) sur le GT1 ;
3. seulement si l'étape 2 échoue proprement, envisager un plugin Metal
   maison au-dessus d'un backend ouvert (Mesa HASVK / i915 porté).

Le GT1 du Celeron 1000M est un Ivy Bridge Gen7 à 6 EU (48 shading units,
650–1000 MHz sur ce modèle), contre 16 EU pour le HD 4000 GT2. Dortania
exclut les iGPU Pentium/Celeron/Atom : GT1, Apple n'a utilisé que GT2 et
au-dessus dans ses Mac. Aucun driver Apple ne connaît donc ce GPU.

## Comment Metal fonctionne, côté application

D'après la documentation Apple, `MTLDevice` représente un GPU : il crée
les objets (buffers, textures, pipelines) et les files de commandes. Une
`MTLCommandQueue` ordonne des `MTLCommandBuffer`, dans lesquels des
encodeurs (`MTLRenderCommandEncoder`, `MTLComputeCommandEncoder`,
`MTLBlitCommandEncoder`) écrivent le travail avant commit. Un seul
encodeur est actif à la fois dans un command buffer.

Conséquence pour un driver : il ne suffit pas de « dessiner ». Il faut
implémenter toute la sémantique d'objets Metal — ressources, états de
pipeline immuables, synchronisation (fences, events), présentation des
drawables — avec les mêmes garanties d'ordre et de durée de vie que
l'API promet aux applications, WindowServer compris.

## La pile réelle sous Metal.framework

Metal.framework ne parle pas au matériel. La pile d'un driver GPU macOS,
telle que les projets communautaires récents la décrivent et la
réimplémentent, est :

```text
Application / WindowServer / Core Image / OpenGL (GL-on-Metal d'Apple)
        |
Metal.framework
        |
Plugin Metal du vendeur (.bundle, chargé dans le processus)
  - sous-classes des classes privées _MTLDevice, _MTLCommandQueue,
    _MTLCommandBuffer, encodeurs, ressources
  - compilateur de shaders : AIR (bitcode LLVM d'Apple) -> code GPU
        |
IOKit user client
        |
Kexts kernel
  - IOAccelerator : surfaces IOSurface, soumission, ordonnancement
  - IOFramebuffer : modes d'affichage, EDID, vblank, scan-out
  - politique d'affichage type AppleGraphicsDeviceControl
        |
GPU (registres, anneaux de commandes, mémoire GTT/PPGTT)
```

Points clés relevés dans les sources communautaires :

- Metal découvre les GPU en matchant des services `IOAccelerator`, lit
  les propriétés `MetalPluginName` / `MetalPluginClassName` du service,
  et charge le bundle correspondant depuis `/Library/GPUBundles` (ou
  `/System/Library/Extensions`). La classe du plugin doit hériter de
  `_MTLDevice`, classe privée mais exportée par Metal.
- Le plugin n'est pas obligé de parler le protocole privé
  `MTLIOAccelDevice` d'Apple : il peut piloter le GPU via les interfaces
  de son propre kext. C'est ce qui rend un driver tiers concevable.
- WindowServer compose le bureau via Metal et IOSurface : l'accélérateur
  doit fournir les surfaces partagées que le plugin rend et que
  WindowServer échantillonne, plus un framebuffer qui présente au bon
  rythme (vblank). Un driver qui ne sert que les applications mais pas
  WindowServer ne donne pas de bureau accéléré.
- Les shaders arrivent au driver en AIR, la représentation intermédiaire
  LLVM d'Apple contenue dans les `.metallib`, pas en code GPU. Le driver
  doit donc contenir un compilateur : AIR -> NIR/SPIR-V -> backend, ou
  AIR -> ISA directement. C'est une des plus grosses pièces du chantier.

## Exemples tiers et ouverts

Trois familles de routes, par difficulté croissante :

1. **Faire tourner le driver Apple d'un GPU cousin** (patch Lilu).
   Exemples : WhateverGreen/WhateverXe et les plugins qui adaptent les
   drivers Intel d'Apple à des générations non supportées, ou le plugin
   Gemini Lake qui fait tourner les drivers Kaby Lake d'Apple sur UHD
   600/605 sous Mojave en corrigeant horloges, topologie GPU et cible du
   compilateur de shaders. C'est notre étape 2 : le GT1 est le cousin
   castré du GT2 HD 4000, même génération Gen7, même framebuffer Capri.
   Si le driver HD 4000 restauré par OCLP accepte le GT1 spoofé, on
   hérite de son Metal legacy sans écrire de compilateur.
2. **Plugin Metal maison au-dessus d'un backend Vulkan ouvert.**
   Exemples communautaires récents : driver NVIDIA NullMoth (plugin
   Metal -> traduction AIR vers SPIR-V -> Mesa NVK -> modules kernel
   ouverts NVIDIA portés sur XNU), driver AMD RDNA4 et Radeon 780M
   (plugin Metal -> Mesa RADV), driver Intel Xe (i915 Linux porté dans
   le kernel macOS, Metal et Vulkan au-dessus). Ces projets prouvent que
   la route existe, mais chacun est un gros chantier multi-mois, et ils
   s'appuient sur des backends Mesa matures pour leur GPU.
3. **Backend ouvert pour Gen7 : Mesa HASVK.** Le driver Vulkan Intel
   d'ANV a été scindé : Gen7/Gen8 (Ivy Bridge, Haswell, Broadwell)
   vivent dans HASVK, maintenu au minimum, jamais formellement conforme
   Vulkan sur Ivy Bridge. Il existe donc du code ouvert qui sait émettre
   des commandes Gen7 et compiler des shaders pour ce GPU, mais pas au
   niveau de maturité de RADV/NVK. Un plugin Metal -> Vulkan HASVK
   hériterait de ses limites, en plus du portage kernel (i915 ou
   équivalent) sous XNU.

## Signature, entitlements, SIP

- Apple pousse DriverKit (extensions en espace utilisateur) et déprécie
  les kexts ; mais il n'existe pas de DriverKit public pour écrire un
  driver GPU/accélérateur Metal. La route réelle reste kext + plugin.
- Un kext distribué normalement exige un certificat Developer ID
  « Signing Kexts », signature et notarisation. Sans cela, chargement
  seulement avec SIP abaissé — ce qui est déjà notre contexte OCLP.
- Le plugin Metal est chargé dans les processus, y compris WindowServer,
  protégé par la validation de bibliothèque : un bundle tiers non signé
  par Apple exige en pratique SIP filesystem abaissé et AMFI relaxé
  (`amfi_get_out_of_my_way` ou AMFIPass), comme le documentent les
  drivers communautaires. Aucun entitlement public ne donne le droit
  d'être un driver Metal.
- Conséquence produit : même réussi, ce driver vivra dans le monde
  OCLP/OpenCore (SIP abaissé, SecureBootModel relâché), pas comme un
  driver « propre » installable sur un Mac verrouillé. C'est acceptable
  pour le PC de Noam, à dire honnêtement aux utilisateurs.

## Ce qu'exigerait un driver Metal GT1 maison

Inventaire minimal, si l'étape 2 (driver Apple HD 4000 sur GT1) échoue :

Kernel (kext) :
- réclamer le PCI `8086:0156`, mapper les BAR, gérer GTT/PPGTT, stolen
  memory, anneaux de commandes Gen7 (render, blit, vidéo), interruptions,
  reset GPU en cas de hang ;
- `IOFramebuffer` : modes LVDS/eDP + HDMI/VGA, EDID, rétroéclairage,
  vblank, curseur matériel si possible ;
- `IOAccelerator` : IOSurface, user clients par processus, soumission et
  fences, politique d'affichage ;
- énergie : RC6, fréquences, veille/réveil — le point qui casse les
  portables.

Utilisateur (plugin `.bundle` dans `/Library/GPUBundles`) :
- sous-classes `_MTLDevice` et compagnie : queues, command buffers,
  encodeurs render/compute/blit, buffers/textures/heaps, samplers,
  états de pipeline, argument buffers au niveau que WindowServer exige ;
- compilateur AIR -> code Gen7, directement ou via NIR/HASVK, avec cache
  de shaders persistant ;
- présentation : drawables IOSurface synchronisés avec le framebuffer ;
- compatibilité : les shaders du compositeur d'Apple (effets, Liquid
  Glass sur les macOS récents) sont le vrai test, pas un triangle.

C'est, à vue de nez, des mois de travail régulier pour une personne qui
connaît déjà Gen7 — et notre rythme est des sessions courtes. D'où
l'ordre des étapes : chaque étape doit livrer quelque chose d'utilisable
seule.

## Faisabilité par étapes

| Étape | Livrable | Difficulté | Risque principal |
|---|---|---|---|
| 1. Framebuffer Capri spoofé | résolution native, bureau logiciel | semaines | connecteurs/dalle inconnus |
| 2. Driver HD 4000 OCLP sur GT1 | GL/Metal legacy partiel | mois | code GT2 (16 EU, Quick Sync) qui panique sur GT1 |
| 3a. Plugin Metal sur HASVK porté | Metal maison limité | très gros | HASVK Gen7 non conforme, portage kernel |
| 3b. Compilateur AIR -> Gen7 direct | Metal maison complet | énorme | surface Metal complète + compositeur Apple |

Recommandation : ne pas ouvrir l'étape 3 avant un résultat net à
l'étape 2 (succès partiel documenté ou échec propre documenté). Si
l'étape 2 donne du GL stable sans Metal, réévaluer : un bureau GL
utilisable vaut mieux qu'un Metal théorique.

## Sources

- Apple, modèle d'exécution Metal (MTLDevice, queues, buffers,
  encodeurs) : https://developer.apple.com/library/archive/documentation/Miscellaneous/Conceptual/MetalProgrammingGuide/Cmd-Submiss/Cmd-Submiss.html
- Apple, Metal 4 (concepts actuels) : https://developer.apple.com/documentation/metal/understanding-the-metal-4-core-api
- Apple, dépréciation des kexts et DriverKit : https://developer.apple.com/support/kernel-extensions/
- Apple, signature des kexts sous SIP : https://developer.apple.com/library/archive/documentation/Security/Conceptual/System_Integrity_Protection_Guide/KernelExtensions/KernelExtensions.html
- Dortania, GPU Intel et exclusion GT1 : https://dortania.github.io/GPU-Buyers-Guide/modern-gpus/intel-gpu.html
- Spécifications GT1 6 EU / Celeron 1000M : https://www.techpowerup.com/gpu-specs/hd-graphics-6eu-mobile.c3132
- Chargement d'un plugin Metal tiers (IOAccelerator, MetalPluginName,
  /Library/GPUBundles) : https://github.com/RX4Darwin/AMDRadeonRDNA4.kext/blob/next/docs/native-metal-spike.md
- Driver Metal tiers complet, couches plugin/Vulkan/kernel :
  https://labs.watchthelight.org/WTLNvidiaGfx/docs/HOW-IT-WORKS/
- Driver AMD RDNA4, contraintes SIP/AMFI du plugin :
  https://github.com/RX4Darwin/AMDRadeonRDNA4
- Driver Intel Xe via i915 porté : https://labs.watchthelight.org/XeGfx/
- Plugin Lilu faisant tourner un driver Apple cousin (Gemini Lake) :
  https://github.com/3CatSpam/macOS-Mojave-Gemini-Lake-Kext
- WhateverXe, adaptation des drivers Intel d'Apple :
  https://olarila.com/topic/48773-whateverxe-intel-xe-lp-graphics-acceleration-for-macos-tiger-lake-alder-lake-n-twin-lake/
- Scission ANV/HASVK, Vulkan Gen7/Gen8 : https://www.phoronix.com/news/Intel-ANV-HASVK-Split-Merged
- État de HASVK sur Ivy Bridge : https://www.phoronix.com/news/Intel-HASVK-Old-Vulkan-Gen7-8
- AIR, bitcode LLVM des shaders Metal, traduction vers NIR :
  https://github.com/Nik300/viva-gpu

Note d'honnêteté : plusieurs projets communautaires cités sont récents et
leurs résultats sont ceux qu'ils annoncent ; ils prouvent l'existence de
la route, pas qu'elle est facile ni transposable telle quelle au GT1.
