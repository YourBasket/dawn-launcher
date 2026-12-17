# Dawn Launcher

A Windows launcher that gets its games from a Google Drive folder. Each folder inside the main folder is one game. Change the files in Drive and everyone's installed copy updates. Push to this repository and everyone is offered the new launcher.

```
Main folder            <- shared as "Anyone with the link: Viewer"
├── First Game
│   ├── FirstGame.exe
│   ├── cover.png      (optional)
│   └── launcher.json  (optional)
└── Second Game
    └── build.zip      (unpacked automatically)
```

## 1. Set up Google Drive

1. Make the main folder. Share it as **Anyone with the link**, role **Viewer**.
2. In the [Google Cloud console](https://console.cloud.google.com/), create a project and enable the **Google Drive API**.
3. Go to **APIs & Services > Credentials > Create credentials > API key**. Edit the key and restrict it to the Google Drive API.

Only give Editor access to people you trust. The launcher runs whatever programs are in this folder.

## 2. Push to GitHub from the Pi

Make an empty **public** repository on GitHub (no README), then run this in this folder:

```bash
git init -b main
git add .
git commit -m "Dawn Launcher"
git remote add origin https://github.com/YOUR-NAME/YOUR-REPO.git
```

Before pushing, add two secrets on GitHub under **Settings > Secrets and variables > Actions**:

| Name | Value |
| --- | --- |
| `DRIVE_FOLDER` | The main folder's link |
| `DRIVE_API_KEY` | Your API key |

Then push:

```bash
git push -u origin main
```

If git asks for a password, use a personal access token. A classic token needs the `repo` and `workflow` scopes; a fine-grained one needs **Contents** and **Workflows** set to read and write.

After a few minutes `DawnLauncher.exe` is on the repository's **Releases** page. Updating games never needs a push, only Drive.

## 3. Update the launcher

```bash
git add -A
git commit -m "What changed"
git push
```

Once GitHub finishes building, launchers show a notice with an **Update now** button. It downloads the new version, swaps it in, and reopens. The first line of your commit message appears in the notice, so write it for players.

The repository must stay public, or launchers can't see new versions.

## Cost

Nothing here needs a paid plan: a public GitHub repository with its standard build machines and releases, a Google Drive API key, and your existing Drive storage. You don't need to turn on billing in Google Cloud; skip any free-trial offer that asks for a card. The `.exe` is unsigned because signing certificates usually cost money.

The secrets stay out of the code, but they are inside the `.exe`, so someone determined could extract the key. That is why step 1 restricts it.

## Game details

Put a `launcher.json` in a game's folder. Every line is optional.

```json
{
  "name": "First Game",
  "version": "1.2",
  "author": "You",
  "description": "Shown on the game's page.",
  "exe": "FirstGame.exe"
}
```

Without `exe`, the launcher picks the most likely program. Covers can be `cover.png`, `.jpg` or `.webp`; wide images look best.

## How updates work

- The launcher checks Drive when it opens and every 5 minutes. New games appear with an Install button.
- Only changed files are downloaded. Files the game creates, such as saves, are kept.
- If a game is open, its update waits until it closes.
- For games with many files, upload one `.zip`. It downloads faster, and nobody can catch an upload halfway through.

## Run it from source

```bash
python -m venv .venv
.venv\Scripts\activate          # Linux: source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

## Windows warnings

The `.exe` lists CProductions as its publisher under **Properties > Details**, but it isn't digitally signed, so Windows still treats the publisher as unknown.

- **SmartScreen** ("Windows protected your PC"): choose **More info > Run anyway**.
- **Smart App Control**: there is no way to allow a single app. It has to be turned off, or the app has to be signed with a trusted certificate. It can also block unsigned games.

## Uninstall

Delete `DawnLauncher.exe` and the folder `%LOCALAPPDATA%\DawnLauncher`. That folder holds the settings and every installed game, so copy out any saves you want first.

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

*Status: not approved yet. Current downloads are unsigned.*

- Committers and reviewers: [YourBasket](https://github.com/YourBasket)
- Approvers: [YourBasket](https://github.com/YourBasket)

Only the launcher is signed. Games are separate programs from the Drive folder and are not covered.

## Privacy

Dawn Launcher has no accounts, ads, analytics or tracking. It connects to two services:

- **Google Drive**, to list and download games.
- **GitHub**, to check for and download launcher updates.

Like any website, they can see your IP address when the launcher connects. Settings and games stay on your PC. Games have their own behavior, which this doesn't cover.

## License

[MIT](LICENSE). Games in the Drive folder are not part of this project.
