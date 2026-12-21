# NIROB FF Library

A Free Fire item library website written in one Python file. No packages to install.

## Features
- Search by item name, icon name or item ID
- Filter by category (avatars, banners, characters, clothes, bundles, weapons, emotes, pets, vehicles, parachutes, backpacks, crates) and by rarity
- Auto check for new items every 10 minutes, with a **Check now** button
- New items get a **NEW** tag and a pop-up, with no page refresh needed
- Item details with Copy ID and image download
- **Download ZIP** of the current list (up to 500 images per ZIP)
- Generic placeholder items (like the red box) are shown last
- Works on phone and desktop

## Run on your computer or phone
Needs Python 3.8 or newer (Pydroid 3 or Termux works on Android).

```
python ff_library.py
```

Open http://127.0.0.1:8000 in your browser.

To open it from another device on the same Wi-Fi:

```
HOST=0.0.0.0 python ff_library.py
```

Then visit `http://YOUR-DEVICE-IP:8000` from the other device.

The first start downloads the item list (about 9 MB), so give it a few seconds. It is saved in the `ff_cache` folder, so later starts are fast.

## Host online (Netlify)
This repo is set up to run on Netlify:

- `public/index.html` is the website page.
- `netlify/functions/api.mts` answers the item search, status, "Check now" and image download requests.
- `netlify/functions/check-items.mts` checks for new items every 10 minutes (on the live site).
- The item list and the "new items" state are saved in Netlify Blobs, so nothing is lost between visits.
- **Download ZIP** is built inside the visitor's browser (up to 500 images), so it is not limited by server time or size limits.

Push to the `main` branch and Netlify deploys it. `netlify.toml` sets everything up, so no build command is needed.

You can still run the Python version (`ff_library.py`) on your own computer, or on Render / Railway / PythonAnywhere (they read the `Procfile`).

## Settings
Set these as environment variables, or edit the top of `ff_library.py`:

| Name | Default | Meaning |
|------|---------|---------|
| `PORT` | 8000 | Port to listen on |
| `HOST` | 127.0.0.1 (0.0.0.0 on hosts) | Address to listen on |
| `UPDATE_EVERY` | 600 | Seconds between auto checks (edit in file) |
| `ZIP_LIMIT` | 500 | Max images per ZIP (edit in file) |

## Other file
`ff_avatar_downloader.py` is a separate tool. It downloads all avatars or banners into a ZIP:

```
python ff_avatar_downloader.py avatars
python ff_avatar_downloader.py banners
python ff_avatar_downloader.py all
```

## Credits and notes
- Item list: [0xMe/ItemID2](https://github.com/0xMe/ItemID2). Its licence allows **non-commercial use only** and requires crediting the creator. Do not sell this site.
- Images come from public GitHub collections: ShahGCreator/icon, 0xme/ff-resources and 90xExe/FreeFireAllIconBy90x.
- Free Fire and all game images belong to Garena. This is a fan-made project and is not affiliated with Garena.
- The newest items may show a placeholder image until the image collections add them.
