"""Play the video of an app for one second, and tell the address that the app reads."""
import sys

from freebox_preview.check import open_hidden

with open_hidden(sys.argv[1]) as check:
    check.wait_until(lambda: check.evaluate("player.position") > 1000 or check.evaluate("player.errorString"), "The video does not play", 20)
    print(check.evaluate("player.errorString") or check.evaluate("player.source.toString()"))
