#!/usr/bin/env python3
"""Run the FAF V1.3 candidate configuration without changing V1.2 callers."""
from pathlib import Path
from runpy import run_path

if __name__ == '__main__':
    run_path(str(Path(__file__).with_name('classify.py')),
             init_globals={'RULE_VERSION': '1.3'}, run_name='__main__')
