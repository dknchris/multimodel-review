#!/usr/bin/env python3
"""Write a standalone page that shows one of the skill's widgets, for the README's images.

Usage: python3 scripts/widget_page.py picker|summary <out.html>
- picker: The options picker as it opens (assets/picker.png).
- summary: The reviewer summary a review ends with, drawn from the sample run below (assets/summary.png).
Then screenshot the page 712 px wide at 2x; the page's title holds its height, as H=<px>.
The theme values stand in for the Claude app's light theme, which supplies them to the real widgets.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
# A made-up run for the README: Three reviewers, with numbers that add up.
SAMPLE = {"note": "7 rounds, 19 findings accepted", "winner": "astra", "rows": [
    {"id": "astra", "name": "Astra", "model": "gpt-6.2-astra", "kind": "g", "effort": "xhigh", "raised": 22,
     "accepted": 16, "alone": 9, "rejected": 6, "p01": 14, "p2": 8, "clean": 1, "minutes": "7.4", "winner": True},
    {"id": "terra", "name": "Terra", "model": "gpt-6.1-terra", "kind": "g", "effort": "max", "raised": 11,
     "accepted": 9, "alone": 2, "rejected": 2, "p01": 6, "p2": 5, "clean": 2, "minutes": "2.7", "winner": False},
    {"id": "opus", "name": "Opus", "model": "claude-opus-5-5", "kind": "c", "effort": "xhigh", "raised": 3,
     "accepted": 1, "alone": 1, "rejected": 2, "p01": 2, "p2": 1, "clean": 3, "minutes": "7.3", "winner": False}]}
PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Widget</title>
<style>
:root{--surface-0:#f5f4ef;--surface-1:#faf9f5;--surface-2:#ffffff;--text-primary:rgba(0,0,0,.9);
--text-secondary:rgba(0,0,0,.6);--text-muted:rgba(0,0,0,.465);--border:rgba(0,0,0,.08);
--border-strong:rgba(11,11,11,.16);--bg-accent:rgba(44,123,229,.12);--text-accent:#185FA5;
--border-accent:rgba(44,123,229,.4);--fill-accent:#2c7be5;--on-accent:#ffffff;--text-danger:#A32D2D}
html,body{margin:0;background:var(--surface-1)}
body{font-family:-apple-system,BlinkMacSystemFont,"Helvetica Neue",Arial,sans-serif;font-size:16px;
color:var(--text-primary);-webkit-font-smoothing:antialiased}
#wrap{width:680px;padding:16px;box-sizing:content-box}
.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
</style></head><body><div id="wrap">
<script>function sendPrompt(){}</script>
WIDGET
</div>
<script>document.title = 'H=' + Math.ceil(document.getElementById('wrap').getBoundingClientRect().height);</script>
</body></html>
"""


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("picker", "summary"):
        sys.exit(__doc__)
    if sys.argv[1] == "picker":
        # The README shows the picker as it looks where Freehand can run, whatever this machine has.
        text = subprocess.run([sys.executable, str(SKILL / "scripts" / "mmr.py"), "picker", "--offline"],
                              capture_output=True, text=True, timeout=60, check=True,
                              env={**os.environ, "MMR_FREEHAND_BIN": ""}).stdout
        widget = text.split("Widget code:\n", 1)[1]
        if widget.count('<div id="mmr" ') != 1:
            sys.exit("The picker's mount tag changed: Update widget_page.py.")
        widget = widget.replace('<div id="mmr" ', '<div id="mmr" data-freehand="1" ')
    else:
        widget = ('<div id="mms"></div>\n<script>window.MMR_SUMMARY=' + json.dumps(SAMPLE) + ";</script>\n<script>\n"
                  + (SKILL / "assets" / "summary.js").read_text() + "</script>")
    Path(sys.argv[2]).write_text(PAGE.replace("WIDGET", widget))
    print(sys.argv[2])


if __name__ == "__main__":
    main()
