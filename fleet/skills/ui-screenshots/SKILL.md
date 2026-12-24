---
name: ui-screenshots
description: "UI work ends with cropped Playwright screenshots of the result, posted where the work is reported. Use at the end of any change a person sees."
---

# UI screenshots

Show screenshots at the end of all work involving a UI (HOUSE_STYLE "Never report UI work as done without screenshots"). Capture with the Playwright MCP tools, which write under the shard's cwd; move the files to the scratchpad after posting. Post with `bin/discord-upload.sh <channel> --caption-file <path> <png>...`, beside the Figma frame where one exists. Crop every screenshot to the part that matters. Do that by capturing the element or a clipped region, not the full viewport.
