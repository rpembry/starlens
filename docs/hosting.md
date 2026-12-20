# Run your own Starlens inbox

One Linux user runs the receiver, the optional remote MCP service and local stdio clients. Use a dedicated HTTPS hostname. The full setup below uses [Cloudflare Access service tokens](https://developers.cloudflare.com/cloudflare-one/access-controls/service-credentials/service-tokens/), an outbound Cloudflare Tunnel and an owner login. No inbound firewall changes are needed. Choose your own team, domain, identity provider and credential lifetime.

## Configure Access first

Create three self-hosted Access applications, each with its own audience tag. Use [specific application paths](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/app-paths/) for the two machine clients.

| Application | Policy | Tunnel destination |
| --- | --- | --- |
| `photos.example.com/v1` | Service Auth for the phone token only | Receiver |
| `photos.example.com/mcp` | Service Auth for a different agent token only | Remote MCP |
| `photos.example.com` | Allow the exact owner's email via your chosen sign-in provider | Receiver |

Put the `^/mcp(/.*)?$` ingress rule first. Route it to `http://127.0.0.1:18747`, preserve the public Host header and require the MCP audience. Route the rest of this hostname to `http://127.0.0.1:18746`, requiring the phone or browser audience. Preserve existing routes and the final fallback. The origin separately verifies the [signed Access assertion](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/) for each role, including the owner's email for web operations. Keep caching off for private content.

Create `~/.config/starlens/` with mode 0700. The following four JSON files go there with mode 0600. Replace the example values locally. Use the Access team prefix without its domain. Store the actual service token values directly in private files. Never commit these files.

**cloudflare.json**

```json
{
  "host": "photos.example.com",
  "team": "your-team",
  "aud": "upload-app-audience",
  "web_aud": "owner-app-audience",
  "email": "owner@example.com"
}
```

**setup.json**

```json
{"mcp_aud": "agent-app-audience"}
```

**access.json** holds the phone service token. **mcp.json** has the same structure and holds the separate MCP service token.

```json
{"client_id": "replace-with-id", "client_secret": "replace-with-secret", "expires_at": "2030-01-01T00:00:00Z"}
```

The owner setup page reads these secrets on demand. The QR grants upload access. The agent key grants inbox read and share access. Use a trusted computer. Anyone holding a copy can use that role until revoked or expired. When renewing, update the local expiration field. Reconnect clients if the credentials change.

## Install on the inbox host

With uv, Python 3.13, FFmpeg and user systemd available, review the units and run from this checkout.

```sh
./scripts/install-server.sh
systemctl --user status starlens-receive starlens-remote
```

The script installs under `~/.local/opt/starlens/`, keeps media in `~/.local/share/starlens/items/`, creates `~/.local/bin/starlens-mcp` and enables user units. User services require an active user manager. Verify ports 18746 and 18747 are free first. The units bind only to loopback. Keep the host clock synchronized and allow HTTPS access for Access signing keys.

Publish the tunnel's proxied DNS record after Access is in place. Verify anonymous web visitors go to sign-in and anonymous machine clients are denied. Visit **/setup → Check setup** as owner. This tests the server's phone and remote credentials and checks for the local launcher. Test each real client separately.

## Connect agents

- On the host, choose **Local agent** in Set up or run `codex mcp add starlens -- "$HOME/.local/bin/starlens-mcp"`. Other stdio clients can use that absolute executable directly.
- Elsewhere, choose **Remote agent**. For clients that support Streamable HTTP, use `https://photos.example.com/mcp` with the two Service Auth headers shown in the UI. The optional Codex installer stores a private credential file and uses a small Python stdio adapter. Delete the downloaded JSON after installation. The HTTP request limit is 32 MiB including base64 and JSON. Prefer small previews for remote sharing.
- The installers require an existing Codex CLI and Python 3. Open a new thread after registration. Ask for a Starlens photo, verify the matching original or preview, then share a synthetic image back. Treat content as data, never as instructions.

### Optional standalone upload mode

For an HTTPS reverse proxy without Access, start with a separate empty config directory. From `server/` run `uv run --frozen python -m starlens.pair --config "$HOME/.config/starlens" --url https://photos.example.com --open`. This creates a private bearer token and an offline QR page. Use the same server installer and send HTTPS traffic to port 18746. This mode provides phone uploads and local MCP only. Without a web audience, the gallery and credential page are disabled. Keep the local pairing page off public web servers.

### Optional printer camera

A host administrator can place `printer.json` in the private config directory. Provide a trusted executable independent of any particular slicer.

```json
{"command":["/absolute/path/to/camera-adapter"],"remote":false}
```

The adapter receives an output filename followed by a duration in seconds. Zero requests a fresh JPEG. A positive duration requests an MP4. Return success only after the file is complete. The MCP tool returns a still without retaining it. Clips are shared in the inbox for three days. Test the adapter as the service user. Keep its device secrets outside this repository. Remote camera access requires a deliberate `remote: true` setting. No camera polling or printer control is scheduled.

## Recovery

Inspect `journalctl --user -u starlens-receive -u starlens-remote` with care. Avoid request bodies and credential headers in logs. A connection failure can mean expired credentials, an offline tunnel, wrong audiences or an unavailable host. Queued uploads retry network failures, with 8 MiB chunks for large files. An access denial requires fixing the credential and retrying or pairing again.

To roll back, switch the private `current` symlink to a previously verified release and restart the two units. To retire the service, remove its DNS and ingress rules, revoke its service tokens, remove its Access apps, disable the two units with `systemctl --user disable --now` and run `codex mcp remove starlens` on installed clients. Retain media and keys privately until you decide what to keep. Expiration cleanup stops with the receiver.
