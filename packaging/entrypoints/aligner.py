"""PyInstaller entry point for the optional Alignment Engine."""
import multiprocessing


if __name__ == "__main__":
    # Required before importing Torch/Transformers in a frozen executable;
    # otherwise multiprocessing resource helpers relaunch the CLI parser.
    multiprocessing.freeze_support()
    from alignment_engine import main
    raise SystemExit(main())
