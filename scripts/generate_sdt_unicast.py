try:
    from .generate_sdt_telecom import main
except ImportError:
    from generate_sdt_telecom import main


if __name__ == "__main__":
    raise SystemExit(main())
