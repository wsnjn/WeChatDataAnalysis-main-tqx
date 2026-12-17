import sys
print("python", sys.version)
try:
    import wx_key
    print("wx_key file:", wx_key.__file__)
    print("attrs:", [a for a in dir(wx_key) if not a.startswith("_")])
except Exception as e:
    print("import 失败:", type(e).__name__, e)
