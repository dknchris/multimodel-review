#!/usr/bin/env python3
"""Write a standalone page that shows the picker as it opens, for the README's image (assets/picker.png).

Usage: python3 scripts/picker_page.py <skill dir> <out.html>
Then screenshot the page 712 px wide at 2x; the page's title holds its height, as H=<px>.
The theme values stand in for the Claude app's light theme, which supplies them to the real widget.
"""
import subprocess
import sys
from pathlib import Path

skill, out = Path(sys.argv[1]), Path(sys.argv[2])
text = subprocess.run([sys.executable, str(skill / "scripts" / "mmr.py"), "picker", "--offline"],
                      capture_output=True, text=True, timeout=60, check=True).stdout
widget = text.split("Widget code:\n", 1)[1]
page = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Picker</title>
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
""" + widget + """
</div>
<script>document.title = 'H=' + Math.ceil(document.getElementById('wrap').getBoundingClientRect().height);</script>
</body></html>
"""
out.write_text(page)
print(out)
