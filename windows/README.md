# PC Windows 11 de traitement

`setup_ssh.ps1` prépare le PC pour que Claude Code (sur le Mac) puisse s'y connecter en SSH :
- installe et démarre le serveur OpenSSH de Windows (démarrage automatique) ;
- ouvre le port 22 et le ping sur tous les profils réseau (les liens Ethernet directs sont classés « Public ») ;
- met PowerShell comme shell SSH ;
- ajoute la clé **publique** du Mac (fichier administrateurs + fichier de l'utilisateur) ;
- affiche et enregistre sur le Bureau (`aeris_ssh_info.txt`) l'utilisateur, le nom du PC, les IP et les cartes réseau.

Lancement (le script demande lui-même les droits administrateur) :

```powershell
irm https://raw.githubusercontent.com/Lucasbk38/PhaserRadarLabs/main/windows/setup_ssh.ps1 -OutFile setup_ssh.ps1
powershell -ExecutionPolicy Bypass -File .\setup_ssh.ps1
```

Il faut Internet une fois (OpenSSH Server vient de Windows Update). On peut le relancer sans risque.
Ensuite, depuis le Mac, sur le même réseau : `ssh <utilisateur>@<nom-du-pc>.local`.
