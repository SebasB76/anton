#!/usr/bin/env python3
import json
import sys
import time
from pathlib import Path

plan = json.loads(Path(__file__).with_name("plan.json").read_text(encoding="utf-8"))
time.sleep(plan.get("wait", 0))
if plan.get("broken"):
    sys.exit("whisper is broken")
print(json.dumps({"text": plan["text"], "language": plan["language"]}))
