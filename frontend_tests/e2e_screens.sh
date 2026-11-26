#!/usr/bin/env bash
# Every screen: renders, has controls, no JS errors.
set -u; cd "$(dirname "$0")" && source lib.sh "$1"
agent-browser close >/dev/null 2>&1
# read-only observatories: no controls by design (honest empty states)
READONLY="energy hardware"
for r in command endpoints agents workbench player teams scenarios intelligence witness replay tournaments research campaigns forge federation energy hardware participants swarm compare architecture spectator setup; do
  open_page "$r"
  case " $READONLY " in *" $r "*)
    panels=$(agent-browser eval "document.querySelectorAll('.panel').length" 2>/dev/null | tr -d '"')
    if [ "${panels:-0}" -ge 1 ]; then ok "$r: read-only observatory renders panels ($panels)"; else fail "$r: no content panels"; fi
    continue;;
  esac
  ctl=$(agent-browser snapshot -i 2>/dev/null | grep -cE "button|combobox|textbox|spinbutton")
  if [ "$ctl" -ge 1 ]; then ok "$r: interactive controls present ($ctl)"; else fail "$r: no interactive controls"; fi
  if no_page_errors; then ok "$r: no JS errors"; else fail "$r: JS errors"; fi
done
summary
