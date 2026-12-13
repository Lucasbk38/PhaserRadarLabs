# radar.ps1 : --forward

Fichiers : windows/radar.ps1 (CRLF conserve, ASCII pur), windows/README.md (section radar.ps1, LF comme avant).

Ajoute :
- `--forward` (alias `--relais`), `--forward-port N` (alias `--relais-port`, defaut 8080, valide 1-65535). `--forward` seul n'implique pas `--serveur` : tunnel uniquement.
- Tunnel : Start-Process ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -L 0.0.0.0:<port>:127.0.0.1:8080 $PI (Hidden, PassThru). Demarre apres la boucle d'attente du serveur si --serveur, sinon tout de suite. Suivi dans $procs (nom 'tunnel'), arrete dans le finally ; dans la boucle de surveillance, s'il meurt : message + relance au plus toutes les 5 s (sans arreter le reste).
- Pare-feu : regle 'Aeris - page radar (forward)' (entrante, TCP, port, Allow, activee) cherchee ; sinon New-NetFirewallRule ; en echec, la commande exacte est affichee, le script continue.
- Adresses : http://<ip>:<port>/ pour chaque IPv4 sauf 127.* et 169.254.*, plus http://<COMPUTERNAME>.local:<port>/.
- Video : avec --cam et --serveur, `--video http://<IP cote cable>:8090` ajoute aux arguments de server.py (IP par Find-NetRoute vers $piHttp, dans un try), sauf si --serveur-args contient --video ; si IP introuvable : message, auto conserve. Note : ceci s'applique meme sans --forward (comme demande ; equivalent a auto pour un navigateur sur le PC).
- Aide (--aide) : en-tete etendu, -TotalCount 11 -> 16.

Verifications :
- pwsh absent du Mac. scp vers aeris-pc:C:/Users/LRC/AppData/Local/Temp/radar_check.ps1 puis PSParser::Tokenize (via -EncodedCommand, car le quoting ssh/zsh mangeait les $) : 0 erreur.
- ASCII : 0 caractere > 127 (verifie en JS ; `file` : ASCII text, with CRLF line terminators ; 229/229 lignes avec CR).
- Pas execute, rien lance sur le materiel, pas de git.

Doutes : non teste a l'execution (Get-NetFirewallPortFilter / Find-NetRoute / comportement du tunnel sur le PC). Si une regle du meme nom existe pour un autre port, une seconde regle homonyme est creee.
