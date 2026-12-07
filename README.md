# CV Tailor

English first, then [français](#français).

## English

### What it does

CV Tailor helps you adapt your résumé and your cover letter to each job ad. You bring your own documents,
the app keeps them organised in profiles on your Mac, and it prepares a tailored version for every job you
apply to. You always read and edit the result before you use it.

Everything stays on your Mac. The app has no account and no subscription.

### Install (3 steps)

You need a Mac with macOS 11 (Big Sur) or later and an internet connection. You do not need to be technical.

1. **Install Python.** Go to <https://www.python.org/downloads/macos/>, download the macOS installer, open it
   and click Continue until it finishes. Any version from 3.9 up is fine (3.12 or 3.13 is a safe pick).
   If Python is already installed, skip this step.
2. **Paste one line in Terminal.** Press Command + Space, type `Terminal` and press Return. Copy the line below,
   paste it into the Terminal window and press Return. It takes a few minutes the first time.

   ```
   curl -fsSL https://raw.githubusercontent.com/maleaumb-lab/cv-tailor/main/scripts/install.sh | bash
   ```

3. **Open the app.** In Finder, open your Home folder, then **Applications**, then double-click **CV Tailor**.
   You can drag it to the Dock to keep it close.

The app is built on your Mac by the pasted line instead of being downloaded as a finished file, which is why
macOS does not show an "unidentified developer" warning.

### Updates

Each time you open CV Tailor, it checks for a newer version and installs it by itself before starting. If you
have no internet at that moment, it simply starts the version you already have. An update never changes your
documents. To repair an installation, paste the install line again: your data is kept.

### Copy-paste mode

Some older Macs cannot run Claude Code, the tool that lets an app talk to Claude directly. CV Tailor works
without it, using **Copy-paste mode**, which needs only a Claude or ChatGPT account in your web browser:

1. When the app needs the AI, it shows a **request**. Click **Copy request**.
2. Click **Open Claude** (or **Open ChatGPT**), paste the request in a new conversation and send it.
3. Copy the answer, come back to CV Tailor and paste it in the box.

The app checks the answer. If something is wrong with it, it tells you and offers a **Copy correction request**
button to send back. Before the first request of each kind, the app shows exactly what will be sent.

You can create profiles, import Word files, browse and edit your documents without any AI.

### Where your data lives

In the folder `~/Library/Application Support/CV Tailor` on your Mac:

- `app.db` holds your profiles, documents and history.
- `files` holds your original files and your exports.
- `runtime` holds the program itself and can always be rebuilt by the install line.

To open it: in Finder, choose **Go > Go to Folder...**, paste `~/Library/Application Support/CV Tailor` and
press Return. Copy `app.db` and `files` somewhere safe to make a backup.

### Uninstall

1. Quit CV Tailor, then drag **CV Tailor** from your **Applications** folder (inside your Home folder) to the
   Trash. This removes the app and keeps your data.
2. To remove everything, including your documents, also move the folder
   `~/Library/Application Support/CV Tailor` to the Trash. This cannot be undone, so back up first if you are
   unsure.

### Privacy

- Your documents and profiles are stored only on your Mac.
- Nothing is sent anywhere unless you send it. In Copy-paste mode you decide what goes to Claude or ChatGPT,
  and the app lists it first.
- The app asks GitHub for the latest version at each launch. That request contains no personal information.
- The app has no account, no tracking and stores no password or API key.

The program is open source under the MIT licence, so anyone can read what it does.

---

## Français

### À quoi ça sert

CV Tailor vous aide à adapter votre CV et votre lettre de motivation à chaque offre d'emploi. Vous apportez vos
propres documents, l'application les range par profil sur votre Mac et prépare une version adaptée à chaque
offre. Vous relisez et modifiez toujours le résultat avant de l'utiliser.

Tout reste sur votre Mac. L'application n'a ni compte ni abonnement.

### Installation (3 étapes)

Il vous faut un Mac sous macOS 11 (Big Sur) ou plus récent, et une connexion internet. Pas besoin d'être
technicien.

1. **Installez Python.** Allez sur <https://www.python.org/downloads/macos/>, téléchargez l'installateur pour
   macOS, ouvrez-le et cliquez sur Continuer jusqu'à la fin. Toute version à partir de la 3.9 convient (la 3.12
   ou la 3.13 est un choix sûr). Si Python est déjà installé, passez cette étape.
2. **Collez une ligne dans le Terminal.** Appuyez sur Commande + Espace, tapez `Terminal` et appuyez sur Entrée.
   Copiez la ligne ci-dessous, collez-la dans la fenêtre du Terminal et appuyez sur Entrée. La première fois,
   cela prend quelques minutes.

   ```
   curl -fsSL https://raw.githubusercontent.com/maleaumb-lab/cv-tailor/main/scripts/install.sh | bash
   ```

3. **Ouvrez l'application.** Dans le Finder, ouvrez votre dossier personnel, puis **Applications**, puis
   double-cliquez sur **CV Tailor**. Vous pouvez la glisser dans le Dock pour l'avoir sous la main.

L'application est construite sur votre Mac par la ligne collée, et non téléchargée comme un fichier déjà fini :
c'est pourquoi macOS n'affiche pas d'avertissement de « développeur non identifié ».

### Mises à jour

À chaque ouverture, CV Tailor cherche une version plus récente et l'installe tout seul avant de démarrer. Sans
internet à ce moment-là, il démarre simplement la version que vous avez déjà. Une mise à jour ne modifie jamais
vos documents. Pour réparer une installation, collez de nouveau la ligne d'installation : vos données sont
conservées.

### Mode copier-coller

Certains Mac anciens ne peuvent pas faire tourner Claude Code, l'outil qui permet à une application de parler
directement à Claude. CV Tailor fonctionne sans lui grâce au **mode copier-coller**, qui demande seulement un
compte Claude ou ChatGPT dans votre navigateur :

1. Quand l'application a besoin de l'IA, elle affiche une **demande**. Cliquez sur **Copier la demande**.
2. Cliquez sur **Ouvrir Claude** (ou **Ouvrir ChatGPT**), collez la demande dans une nouvelle conversation et
   envoyez-la.
3. Copiez la réponse, revenez dans CV Tailor et collez-la dans la zone prévue.

L'application vérifie la réponse. Si quelque chose ne va pas, elle vous l'explique et propose un bouton
**Copier la demande de correction** à renvoyer. Avant la première demande de chaque type, l'application montre
exactement ce qui sera envoyé.

Vous pouvez créer des profils, importer des fichiers Word, consulter et modifier vos documents sans aucune IA.

### Où sont vos données

Dans le dossier `~/Library/Application Support/CV Tailor` de votre Mac :

- `app.db` contient vos profils, vos documents et votre historique.
- `files` contient vos fichiers d'origine et vos exports.
- `runtime` contient le programme lui-même et peut toujours être refait avec la ligne d'installation.

Pour l'ouvrir : dans le Finder, choisissez **Aller > Aller au dossier...**, collez
`~/Library/Application Support/CV Tailor` et appuyez sur Entrée. Copiez `app.db` et `files` dans un endroit sûr
pour faire une sauvegarde.

### Désinstaller

1. Quittez CV Tailor, puis glissez **CV Tailor** depuis votre dossier **Applications** (dans votre dossier
   personnel) vers la Corbeille. Cela retire l'application et garde vos données.
2. Pour tout supprimer, y compris vos documents, mettez aussi le dossier
   `~/Library/Application Support/CV Tailor` à la Corbeille. C'est irréversible : faites d'abord une sauvegarde
   en cas de doute.

### Confidentialité

- Vos documents et vos profils sont stockés uniquement sur votre Mac.
- Rien n'est envoyé nulle part sans que vous l'envoyiez. En mode copier-coller, vous décidez de ce qui part vers
  Claude ou ChatGPT, et l'application le liste d'abord.
- À chaque ouverture, l'application demande à GitHub quelle est la dernière version. Cette demande ne contient
  aucune information personnelle.
- L'application n'a ni compte, ni suivi, et ne garde aucun mot de passe ni clé d'API.

Le programme est libre (licence MIT) : tout le monde peut lire ce qu'il fait.
