import sys

if __name__ == '__main__':
    if '--diagnose' in sys.argv:
        from common.diagnose import main
    elif '--monitor' in sys.argv:
        from common.monitor import main
    else:
        from ui.dashboard import main
    main()
