"""Windows 双击启动，无需保持命令行窗口。"""
if __name__ == "__main__":
    try:
        from arena.launcher import launch
        launch()
    except Exception as exc:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(exc), "股市基咪斗 · 启动提示", 0x30)
