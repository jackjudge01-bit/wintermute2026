#!/bin/bash
# Download attachments from one page of an OCC forum thread.
# Defaults (per user standing instructions):
#   - skip individual JPGs (thumbnails)
#   - unpack archives after download (zip/rar/7z)
#   - multi-part archives: only unpack once ALL parts of the set are present
# Usage: bash download_page.sh <page_number> <id1> <id2> ...
# Requires /tmp/occ_cookies.txt with a valid logged-in session.

PAGE=$1
shift
IDS="$@"

OUTDIR="/home/jack/Videos/occ-thread-84798/page${PAGE}"
mkdir -p "$OUTDIR"
cd "$OUTDIR"

urldecode() {
  python3 -c "import urllib.parse,sys; print(urllib.parse.unquote(sys.argv[1]))" "$1" 2>/dev/null
}

# --- PASS 1: download everything that isn't an individual JPG ---
declare -A ID_TO_FILE
for id in $IDS; do
  headers=$(curl -s -b /tmp/occ_cookies.txt -I \
    "https://forum.oneclickchicks.com/attachment.php?attachmentid=$id" \
    -H "User-Agent: Mozilla/5.0")

  ctype=$(echo "$headers" | grep -i "^Content-Type:" | cut -d' ' -f2- | tr -d '\r')
  rawname=$(echo "$headers" | grep -i "^Content-[Dd]isposition:" | \
    sed 's/.*filename="\([^"]*\)".*/\1/' | tr -d '\r')
  filename=$(urldecode "$rawname")
  [ -z "$filename" ] && filename="attachment_$id.bin"

  # Skip individual JPGs
  case "${filename,,}" in
    *.jpg|*.jpeg) echo "SKIP-JPG $filename"; continue ;;
  esac
  # Skip HTML error pages
  case "$ctype" in
    text/html*) echo "FAIL $id (HTML error)"; continue ;;
  esac

  if [ -f "$filename" ]; then
    echo "EXISTS $filename"
    ID_TO_FILE[$id]="$filename"
    continue
  fi

  echo "DOWNLOADING [$id] $filename ($ctype)"
  curl -s -b /tmp/occ_cookies.txt \
    -o "$filename" \
    "https://forum.oneclickchicks.com/attachment.php?attachmentid=$id" \
    -H "User-Agent: Mozilla/5.0"

  size=$(stat -c%s "$filename" 2>/dev/null || echo 0)
  if [ "$size" -lt 1000 ] && file "$filename" | grep -qi "html\|text"; then
    echo "FAIL $id (HTML error page, removing)"
    rm -f "$filename"
    continue
  fi
  echo "OK $filename ($size bytes)"
  ID_TO_FILE[$id]="$filename"
done

# --- PASS 2: unpack archives; multi-part sets only when all parts present ---

# group multi-part sets: stem -> list of files
declare -A PARTSETS
for id in "${!ID_TO_FILE[@]}"; do
  f="${ID_TO_FILE[$id]}"
  fl="${f,,}"
  # detect part naming: .001 .002, .part1.rar, .part01.rar, _1.7z.002 etc
  if [[ "$fl" =~ ^(.*)\.(part0*1\.rar|part0*[0-9]+\.rar|0*[0-9]{3}|7z\.0*[0-9]+|zip\.0*[0-9]+)$ ]]; then
    stem="${BASH_REMATCH[1]}"
    PARTSETS[$stem]+="$f "
  fi
done

expected_parts() {
  # how many parts does a set claim? highest numbered part present is our best guess
  local files="$1" max=0 n
  for f in $files; do
    fl="${f,,}"
    if [[ "$fl" =~ part0*([0-9]+)\.rar$ ]]; then n=${BASH_REMATCH[1]}
    elif [[ "$fl" =~ \.0*([0-9]{3})$ ]]; then n=${BASH_REMATCH[1]}
    elif [[ "$fl" =~ 7z\.0*([0-9]+)$ ]]; then n=${BASH_REMATCH[1]}
    elif [[ "$fl" =~ zip\.0*([0-9]+)$ ]]; then n=${BASH_REMATCH[1]}
    else n=1; fi
    n=$((10#$n))
    [ $n -gt $max ] && max=$n
  done
  echo $max
}

unpack_single() {
  local f="$1"
  case "${f,,}" in
    *.zip) unzip -n "$f" && echo "UNPACKED $f" ;;
    *.rar) unrar x -o- "$f" && echo "UNPACKED $f" ;;
    *.7z) 7z x -y "$f" && echo "UNPACKED $f" ;;
  esac
}

# handle multi-part sets
for stem in "${!PARTSETS[@]}"; do
  files="${PARTSETS[$stem]}"
  count=$(wc -w <<< "$files")
  maxpart=$(expected_parts "$files")
  if [ "$count" -lt "$maxpart" ] && [ "$maxpart" -gt 1 ]; then
    echo "WAITING-PARTS $stem ($count of $maxpart parts present)"
    continue
  fi
  # first part is what unpackers want
  first=""
  for f in $files; do
    fl="${f,,}"
    if [[ "$fl" =~ (part0*1\.rar|\.001|7z\.0*1|zip\.0*1)$ ]]; then first="$f"; break; fi
  done
  [ -z "$first" ] && first=$(awk '{print $1}' <<< "$files")
  echo "UNPACKING-SET $stem ($count parts, starting at $first)"
  unpack_single "$first"
done

# handle standalone archives (not part of a set)
for id in "${!ID_TO_FILE[@]}"; do
  f="${ID_TO_FILE[$id]}"
  fl="${f,,}"
  case "$fl" in
    *.part*.rar|*.0[0-9][0-9]|*.7z.0*|*.zip.0*) continue ;;  # handled above
    *.zip|*.rar|*.7z) unpack_single "$f" ;;
  esac
done

echo "PAGE $PAGE COMPLETE"
