"""Fill prompt.txt with the actions (JSON object from check_missing.py) for one `claude -p` run."""
import json
import sys

actions = json.loads(sys.argv[1])
template = open("/app/prompt.txt", encoding="utf-8").read()
import os
sys.stdout.write(template.replace("__ACTIONS__", json.dumps(actions, ensure_ascii=False))
                 .replace("__BOARD_KEY__", os.environ["FIGMA_BOARD_KEY"]))
