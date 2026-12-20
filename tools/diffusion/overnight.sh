#!/bin/bash
# Sequential overnight queue: benchmark (6 scenes), then the 20-scene batch. One GPU job at a time.
cd "$(dirname "$0")"
python3 benchmark.py
DEANDOS_PROMPTS=prompts_batch.json python3 benchmark.py
