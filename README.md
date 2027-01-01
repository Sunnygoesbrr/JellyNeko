# JellyNeko (=◕ᆽ◕=)

**Show what you are watching on Jellyfin in your Discord profile.**

JellyNeko is a small Windows app. It sits in the tray, notices what you play on your [Jellyfin](https://jellyfin.org) server, and shows it on Discord with the cover, the episode and the time.

![A Discord profile showing an anime with cover, title, episode and progress](docs/images/discord-profile.png)

Your friends see it in their friend list and under **Active Now**, too:

![The friend list in Discord showing title and episode below the name](docs/images/discord-friends.png)

![Active Now in Discord showing title and episode below the name](docs/images/discord-active-now.png)

## What it does

- Shows **anime, movies and TV shows** with cover, title, episode and progress
- Finds the right anime on MyAnimeList or AniList and links to it
- Shares **only the libraries you select**. Everything else stays private
- Works with a server at home or somewhere else
- Needs only a normal Jellyfin account, no administrator
- Lets you change what Discord shows, including your own emojis

The Status page shows whether everything works and what Discord gets:

![The JellyNeko status page with a preview of what Discord shows](docs/images/status.png)

## Get started

You need a Windows PC with the Discord app, and a Jellyfin account.

1. Open the [**latest release**](../../releases/latest) and download the ZIP file.
2. Right-click the ZIP file and choose **Extract All**. Do not start JellyNeko from inside the ZIP file.
3. Start `JellyNeko.exe`. A short setup guides you through the rest.

> **Windows shows a blue warning?** JellyNeko is a free project without a paid certificate, so Windows does not know it yet. If you downloaded it from this page, choose **More info** and then **Run anyway**.

### The setup

| 1. Find your server | 2. Sign in with a code | 3. Choose what to share |
|---|---|---|
| ![Choose where your Jellyfin server is](docs/images/setup-server.png) | ![Enter the code in Jellyfin](docs/images/setup-code.png) | ![Select the libraries Discord may show](docs/images/setup-libraries.png) |

Then play something. It appears on Discord after a few seconds.

**Nothing on Discord?** Check that the Discord app is running on the same PC, and that sharing your activity is turned on in Discord's settings.

## Make it yours

Choose what Discord shows for each kind of media. The example changes while you edit.

![The Discord display settings with a live example](docs/images/discord-display.png)

## Your privacy

- Your settings stay in the JellyNeko folder on your PC. There is no JellyNeko account and no tracking.
- Your Jellyfin password is sent to your server once and is not saved. Your sign-in is stored encrypted.
- To find covers and links, JellyNeko contacts your Jellyfin server and, for anime, MyAnimeList or AniList. Covers that do not come from TMDB reach Discord through the free image service wsrv.nl, which crops them so they stay sharp. You can turn this off.
- JellyNeko asks GitHub when it starts and then once a day whether there is a new version. It never downloads an update by itself, and you can turn this off.
- Log files can contain your server address and the titles you watched. Look through them before you share them.

[More about what JellyNeko connects to](docs/GUIDE.md#what-jellyneko-connects-to)

## Remove JellyNeko

1. In JellyNeko, open **Settings → General** and turn off **Start with Windows**.
2. Right-click the cat in the tray and choose **Quit**.
3. Delete the JellyNeko folder.

That is all. Your settings, covers and logs are in that folder. While it runs, JellyNeko also uses a temporary folder in Windows and removes it when you quit.

Your Jellyfin server may still list **JellyNeko** as a device. The administrator of the server can remove it there.

## Help

The [**guide**](docs/GUIDE.md) explains every part of JellyNeko. If something does not work, [open an issue](../../issues) and describe what you did and what happened.

## License

JellyNeko is free for everyone. You may use, change and share it under the [MIT License](LICENSE).

## Credits

JellyNeko uses data and images from [MyAnimeList](https://myanimelist.net), [AniList](https://anilist.co), the [Fribb anime lists](https://github.com/Fribb/anime-lists) and [wsrv.nl](https://wsrv.nl). Emoji graphics come from [Twemoji](https://github.com/jdecked/twemoji), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

It is built with [Python](https://www.python.org), [Requests](https://github.com/psf/requests) (Apache 2.0), [Pillow](https://github.com/python-pillow/Pillow) (MIT-CMU), [pystray](https://github.com/moses-palmer/pystray) (LGPL 3.0) and [PyInstaller](https://pyinstaller.org).

JellyNeko is an independent project. It is not connected to Jellyfin, Discord, MyAnimeList or AniList.

The names, titles and covers in the pictures are examples. The cover was drawn for this page.
