#!/data/data/com.termux/files/usr/bin/bash
# install.sh — one-shot Termux bootstrap for the field node.
# Run INSIDE Termux on the phone, from the directory holding this repo's
# phone/ subdir (e.g. after `git clone` or after scp'ing it across).
#
#   cd phone-node/phone && bash install.sh
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
FIELD_HOME="$HOME/field"

echo "== packages =="
pkg update -y >/dev/null
pkg install -y termux-api rsync openssh jq coreutils findutils

echo "== layout =="
mkdir -p "$FIELD_HOME"/{bin,conf,spool/outbox,state,logs}
install -m 755 "$HERE/field-collect.sh" "$FIELD_HOME/bin/field-collect.sh"
install -m 755 "$HERE/field-upload.sh"  "$FIELD_HOME/bin/field-upload.sh"
install -m 755 "$HERE/field-node.sh"    "$FIELD_HOME/bin/field-node.sh"
if [ ! -f "$FIELD_HOME/conf/field.conf" ]; then
    install -m 600 "$HERE/field.conf.example" "$FIELD_HOME/conf/field.conf"
    echo "   wrote default $FIELD_HOME/conf/field.conf — EDIT IT"
else
    echo "   kept existing field.conf"
fi

echo "== ssh key =="
if [ ! -f "$HOME/.ssh/id_ed25519" ]; then
    mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
    ssh-keygen -t ed25519 -N '' -f "$HOME/.ssh/id_ed25519" -C "field-node@$(hostname)"
fi

echo "== boot hook =="
mkdir -p "$HOME/.termux/boot"
cat >"$HOME/.termux/boot/field-node.sh" <<'EOF'
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
exec "$HOME/field/bin/field-node.sh"
EOF
chmod 755 "$HOME/.termux/boot/field-node.sh"

echo
echo "== MANUAL STEPS THAT CANNOT BE AUTOMATED =="
echo " 1. Install the Termux:API app from F-Droid (same signing key as Termux)."
echo " 2. Install the Termux:Boot app from F-Droid, open it once."
echo " 3. Settings > Apps > Termux > Battery > Unrestricted."
echo " 4. Settings > Apps > Termux > Permissions > Location > Allow all the time."
echo " 5. Edit $FIELD_HOME/conf/field.conf (REMOTE_HOST, HOME_BSSIDS)."
echo
echo "== add this key on wintermute =="
echo "   echo '$(cat "$HOME/.ssh/id_ed25519.pub")' >> ~/.ssh/authorized_keys"
echo
echo "== start =="
echo "   ~/field/bin/field-node.sh &"
echo "   # watch it:  tail -f ~/field/logs/collect.log ~/field/logs/upload.log"
