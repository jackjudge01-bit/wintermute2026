# Khan OpenClaw LAN access without authentication

Khan's gateway is configured for `bind: lan` and `auth.mode: none`. OpenClaw
2026.11.2 refuses that combination in two places, so this local patch disables
those two refusal checks. The live service uses this package path:

`/home/enterprise/khan/.npm-global/lib/node_modules/openclaw/dist`

Run the patch as the `khan` account:

```sh
sudo -u khan python3 /home/jack/projects/wintermute2026/apps/openclaw-khan-lan-noauth/apply_patch.py
```

Check the installed patch:

```sh
sudo -u khan python3 /home/jack/projects/wintermute2026/apps/openclaw-khan-lan-noauth/apply_patch.py --check
```

Then restart and inspect the gateway:

```sh
sudo -u khan XDG_RUNTIME_DIR=/run/user/1005 \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1005/bus \
  systemctl --user restart openclaw-gateway.service
```

This gives unauthenticated gateway access to devices that can reach the LAN
listener. OpenClaw package updates can replace the patched files; rerun the
patch script after confirming the new version still has the expected guards.
The script saves timestamped backups and refuses to edit an unexpected source
version.
