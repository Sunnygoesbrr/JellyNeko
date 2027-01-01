# JellyNeko guide

JellyNeko shows your current Jellyfin playback in Discord. It runs on the PC where Discord is running; Jellyfin can be on another machine.

## Setup

1. Put `JellyNeko.exe` in a folder of its own and start it. It keeps its settings in that folder.
2. Choose where your Jellyfin server is. **In my home network** finds it automatically. For **Somewhere else**, enter the address you open Jellyfin with in your browser.
3. Sign in. JellyNeko shows a code. Choose **Open Jellyfin**, sign in there with your name and password if asked, and enter the code.
4. Select the libraries Discord may show and whether each one contains anime, movies or TV shows. Everything else stays private.

**Do not choose Quick Connect on the Jellyfin sign-in page.** It shows a different code, which JellyNeko cannot use. If you are already signed in on another device, click your profile picture there and choose **Quick Connect**.

**If the server has Quick Connect turned off**, use your Jellyfin name and password. The password is sent to your server once and is not saved. At home, administrators can also use an API key.

To change something later, open **Settings → General → Run setup again**. Your current settings stay until you finish.

Discord needs no setup: JellyNeko comes with its own Discord application. To use yours, enter its Application ID under **Settings → Connections**. A MyAnimeList Client ID is optional; without it, JellyNeko uses AniList.

To end JellyNeko's access to your server, remove the **JellyNeko** device in Jellyfin.

## The window

**Status** shows whether everything is connected and what was last sent to Discord. Click the cover for a larger view. **Pause sharing** stops showing your activity until you choose **Resume sharing**.

**Problems** lists titles that were not found or have missing details. It names a possible cause, such as a wrong file name, and what you can do. An episode whose file name has the number of a different, existing episode cannot be detected.

**Settings** has a round **?** next to many options. Point to it for an explanation.

**Log** shows what JellyNeko did.

## Closing the window

The first time you close the window, JellyNeko asks whether it should keep running in the tray and start with Windows. You can change both under **Settings → General**. Right-click the cat in the tray to open the menu or quit.

**Start with Windows** is off unless you turn it on. It adds one shortcut to your Windows Startup folder. Turning it off removes the shortcut.

JellyNeko opens on the Status page. To return to the page you used last, turn on **Reopen on the page I used last**.

## Updates

The version is shown at the bottom right of the window:

- **Green check mark:** you have the newest version.
- **Yellow exclamation mark:** there is a new version. Click it to open the download page.
- **Only the number:** JellyNeko could not check, or the check is turned off.

When there is a new version, the Status page shows a line with the button **Open download page**. JellyNeko never downloads or installs an update by itself. To update:

1. Download the new ZIP file and extract it.
2. Right-click the cat in the tray and choose **Quit**.
3. Copy the new files into your JellyNeko folder and replace the old ones. Your settings stay.

JellyNeko searches when it starts and every day at 15:00. If the PC was asleep at that time, it searches after waking up. Under **Settings → General** you can search at once with **Check for updates**, choose another time, turn off the daily search, or turn off **Tell me about new versions** completely.

## Change what Discord shows

- **Settings → Libraries:** choose whether a library is handled as **Anime**, **Movie** or **TV show**.
- **Settings → Discord display → Your friends see:** choose what appears below your name in the friend list and under **Active Now**: title and episode, only the title, or only the cat.
- **Settings → Discord display:** choose what Discord shows for each kind of media. The example changes while you edit.
- **Advanced display settings** (on the same page): change the text that appears when someone points at the cover or the play symbol, or make your own emoji set. Enter a name and one emoji per box, or paste a whole list, then select **Save emoji set**.

Even more options are in `config.toml`. Open it with **Settings → General → Open config**. Saved changes take effect without restarting. `config.example.toml` explains every option.

## Backups and reset

Open **Settings → Reset & backups**.

- A backup contains your settings and your encrypted sign-in. The sign-in can only be restored by the same Windows account on the same PC.
- Restoring a backup first saves your current settings.
- JellyNeko keeps the newest 10 backups. You can change the number.
- **Reset everything** returns JellyNeko to the state of a fresh download: settings, connections, temporary data, logs and the Windows startup shortcut are removed. Choose **Back up and reset** to save everything first. Older backups stay unless you tick **Also delete my older backups**.

## What JellyNeko stores

Everything is in the JellyNeko folder, except the optional startup shortcut. While it runs, JellyNeko also unpacks itself into a temporary Windows folder (about 40 MB) and removes it when you quit. If your PC was switched off without quitting, JellyNeko removes the old folder at the next start. **Settings → Data & sources** opens each location.

| File or folder | Contents |
|---|---|
| `config.toml`, `preferences.json` | Your settings |
| `credentials.dat` | Your sign-in, encrypted by Windows for your account |
| `cache` | Temporary anime information and covers |
| `backups` | Your backups |
| Log files | What JellyNeko did, including titles and your server address |

**Delete temporary data** only empties `cache`. JellyNeko downloads what it needs again.

## What JellyNeko connects to

| Service | What for |
|---|---|
| Your Jellyfin server | To see what you are playing, and for movie and TV details |
| Discord on your PC | To show your activity |
| MyAnimeList or AniList | To find anime titles, covers and links |
| GitHub (Fribb anime lists) | A list of about 6 MB that connects anime IDs. It is checked about once a week when needed; you can turn this off under **Settings → Data & sources** |
| GitHub (JellyNeko) | To see whether there is a new version, when JellyNeko starts and once a day. You can turn this off under **Settings → General** |
| wsrv.nl | To crop covers to a square, so they stay sharp in Discord. Not used for covers from TMDB, or if you set **Settings → Discord display → Cover shape** to **Original** |

Connection tests contact the service you test.

## Anime IDs from NFO files

*Only for people who manage their own library with NFO files.*

JellyNeko does not read NFO files itself. Jellyfin reads them during a library scan, and JellyNeko uses the IDs Jellyfin reports. An episode NFO can contain:

```xml
<uniqueid type="myanimelist">31772</uniqueid>
<uniqueid type="anilist">21416</uniqueid>
<uniqueid type="myanimelist_episode">3</uniqueid>
```

After changing an NFO file, scan the library in Jellyfin. A valid ID selects that exact entry; `myanimelist_episode` identifies the episode within a collection entry. Without a valid ID, JellyNeko searches by title and may show a notice under **Problems**.

For movies and TV shows, covers and IDs come from Jellyfin. JellyNeko prefers covers from TheMovieDb, then TheTVDB, then Fanart.

## Build from source

You need Windows and Python 3.15. In the folder with the source code:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe build.py
```

The script runs the tests first and then creates the ZIP file in `dist`. To start JellyNeko without building it, use `.venv\Scripts\python.exe main.py`.
