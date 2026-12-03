"""Run the reproducible Phase 2 offline stages."""

import argparse

from threadpoolctl import threadpool_limits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["prepare", "scenarios", "simulate", "train", "evaluate", "all"])
    args = parser.parse_args()
    with threadpool_limits(limits=1, user_api="blas"):
        if args.stage in ("prepare", "all"):
            from .dataset import prepare
            prepare()
        if args.stage == "scenarios":
            from .dataset import scenario_inventory
            from .features import read_archives
            for item in scenario_inventory(read_archives()):
                print(item.partition, item.event, item.name, item.end.isoformat(), len(item.hourly))
        if args.stage in ("simulate", "all"):
            from .dataset import build, load_domain
            build(load_domain())
        if args.stage in ("train", "all"):
            from .training import train
            train()
        if args.stage in ("evaluate", "all"):
            from .assessment import evaluate
            evaluate()


if __name__ == "__main__":
    main()
