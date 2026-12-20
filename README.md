# Starlens

Show an agent what you're looking at. Open the Android camera, light the subject, and take a photo or a short video. Starlens sends it to your own temporary inbox. You can also select existing photos and videos with Android's system picker.

**[Download the Android app](https://github.com/rpembry/starlens/releases/latest/download/Starlens.apk)** · [Set up a server](docs/hosting.md) · [MIT license](LICENSE)

The APK has no preset server or credentials. You need an inbox you operate or trust.

## First use

1. On a computer, open your inbox's **Set up** page and choose **Android → Show pairing code**.
2. Install the APK on Android 8.0 or newer. Allow camera access. In Starlens, tap **Pair device → Scan code**.
3. Keep the white border of the private QR in view and tap the code in the camera preview to focus. Check the displayed HTTPS host and tap **Connect**. Confirming also sends anything you queued before pairing.

**Pair without scanning** on version 1.0.1 or later. Open **Set up** on the phone, then choose **Android → Pair on this phone without scanning → Download phone file**. In Starlens, tap **Pair device → Import pairing file** and select `starlens-phone.json` from Downloads. Verify your inbox address and tap **Connect**. Delete the file from Downloads after pairing. Anyone with a copy can upload to your inbox.

The rear camera opens with the torch on when supported. Tap the subject to focus. Pinch to zoom. Choose **Off** for shiny surfaces or **Flash** for one burst on a still. **Settings** lets you change the starting light. In **Video**, the microphone is off until you turn it on. **Library** only shares selected items. No full-library permission is needed.

The header shows whether the phone has sent everything. A capture made offline waits in the private outbox. Tap the status for retry controls. After a receipt, Starlens clears the phone copy it created. It never deletes a library original. Save anything you want to keep from the gallery.

## Share a turn

An agent might say “Open Starlens and take one photo of the nozzle from the side.” With [Codex notifications](docs/hosting.md#codex-notifications) enabled, it gets a count of new photos and clips when you send a prompt or the agent finishes a tool call. Each conversation sees its own unread items. A notice, listing or metadata lookup leaves them unread.

On a configured local Codex host, an agent explicitly asking for a new photo can call `starlens_request_photo(action="request")`. The first new phone photo can then wake that conversation once within ten minutes. The follow-up uses model tokens. You can ask the agent to cancel. There is one shared inbox, so only one conversation can reserve the next photo at a time. The app cannot tell which subject a photo shows.

| MCP tool | Use |
| --- | --- |
| `starlens_list` | Filter by `unread_only`, `since`, `batch` or `ids`. Optional `wait_seconds` up to 50. |
| `starlens_notifications` | Receive counts of previously unannounced unread photos and videos. Can wait up to 50 seconds. |
| `starlens_mark_viewed` | Acknowledge the `ids` of originals actually opened from a local path or assembled from chunks. |
| `starlens_request_photo` | Request, check or cancel a single local Codex follow-up when enabled. |
| `starlens_get` | Get a single item's metadata and its absolute path on the host. |
| `starlens_preview` | Return a scaled, correctly oriented JPEG or a video frame at `seconds`. |
| `starlens_read` | Read a chunk of original bytes for clients without filesystem access. |
| `starlens_share` | On request, add an image or clip from an absolute local `path` or `base64_data`. Remote clients use base64 only. |
| `starlens_printer_peek` | Ask the optional printer adapter for one still or a 1–30 second clip. |

Local agents can open originals in place. Remote agents get previews and bounded reads without host paths. The browser gallery supports filtering, zoom, playback, download and confirmed deletion. Agents have no delete tool.

Codex supplies the conversation ID. Other MCP clients should pass a stable, opaque `conversation_id` with each call. A successful preview, a full single-call read or sending an item marks it viewed for that conversation. Starlens cannot see what other programs do with a local path. After viewing an original outside MCP, call `starlens_mark_viewed`. The conversation markers expire with the item. They organize a shared inbox and do not restrict who can access a share.

## Privacy and retention

The default lifetime is **three days**. Choose 1–30 days for new shares. The server counts from arrival and hides expired items immediately. Cleanup runs about once a minute while the receiver is up. Unsent copies have the same time budget from capture, with cleanup scheduled by Android. A batch groups captures in one app process until a five-minute gap. The phone's recorded time for an import is the time it was selected.

Every client with inbox read access can see all active shares. Images and clips may contain location, sound and other metadata. Original files keep their embedded metadata. Treat media as untrusted data. The network proxy terminates HTTPS. Stored originals depend on your host's storage protections. Deletion and expiration cannot recall downloads, backups, or content already seen by an agent.

Keep pairing codes, downloaded credentials, keys and captures private. Rotate a lost device's credential through your identity provider. Install only from a trusted release or build from source.

## Build and test

Use JDK 17 with the Android 35 SDK, Build Tools 35, and the included Gradle wrapper.

```sh
cd android
./gradlew :app:assembleDebug :app:lintRelease
```

The debug APK is in `app/build/outputs/apk/debug/`. For release, build `:app:assembleRelease`, check alignment with `zipalign` and sign with Android Build Tools `apksigner` using your own private key. Future upgrades require the same signing key.

The server targets Linux with uv, Python 3.13 and FFmpeg including ffprobe and the fd protocol.

```sh
cd server
uv run --frozen --python 3.13 pytest -q tests
```

To exercise the pairing dialog and download with synthetic credentials in Chromium, run these optional checks from `server/`.

```sh
uv run --frozen --with playwright playwright install chromium
uv run --frozen --with playwright pytest -q tests/test_setup_view.py
```

For a device check, use a test inbox. Scan the code from a laptop-sized browser window and check the confirmation host in portrait and landscape. Test importing the phone file separately. Capture two stills and a silent clip, then select two images including one over 8 MiB. Verify the queue drains, local bytes match, remote previews render, and deleting one test item leaves the others. Check real LED behavior on the target phone.
