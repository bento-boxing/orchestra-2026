#!/usr/bin/env bash
# Run one jury and stream its events into the web Studio's "Live" view.
#
#   bash scripts/live_jury.sh --seed 1                  # real jury (~2-3 min, ~$0.07)
#   bash scripts/live_jury.sh --seed 1 --backend fake   # free dry run (finishes in about a second)
#
# Extra args go to `python -m engine.run`. Keep `npm run dev` running in web/ and open the
# Studio, then pick Live. Results go to a temp file, not to data/.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
events="$root/web/public/live/events.jsonl"
out="$(mktemp "${TMPDIR:-/tmp}/live_jury.XXXXXX")"
mv "$out" "$out.jsonl" && out="$out.jsonl"

mkdir -p "$(dirname "$events")"
: > "$events"   # clear: the Studio sees the file shrink and starts over

echo "live events: $events"
echo "results:     $out"
cd "$root"
uv run python -m engine.run --n 1 --out "$out" --live-jsonl "$events" --live "$@"
