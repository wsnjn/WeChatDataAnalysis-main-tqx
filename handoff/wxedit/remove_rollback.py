"""彻底去掉回滚：前端提示语 + 旧 Tkinter 界面按钮 + 写回失败自动回滚。"""
import re

# 1) 前端提示语
p1 = r"D:\weflow\wxedit\web\index.html"
s = open(p1, encoding="utf-8").read()
s = s.replace("原图会备份，可随时回滚。", "原图会另存一份。")
s = s.replace("原图会备份，可随时回滚", "原图会另存一份")
open(p1, "w", encoding="utf-8").write(s)
print("前端提示语残留:", "可随时回滚" in s)

# 2) 旧 Tkinter 界面
p2 = r"D:\weflow\wxedit\app.py"
a = open(p2, encoding="utf-8").read()
btn = '        ttk.Button(bottom, text="② 回滚最近一次备份", command=self.rollback).pack(side="left", padx=6)'
if btn in a:
    a = a.replace(btn, "        # 回滚功能已移除（按需求不再提供）")
a = a.replace("restored = wbverify.rollback_from(bak, live_folder)",
              "restored = []  # 回滚已停用：写回失败只报告，不再自动恢复备份")
open(p2, "w", encoding="utf-8").write(a)
print("app.py 回滚按钮残留:", "回滚最近一次备份" in a)
print("app.py 自动回滚残留:", "rollback_from(bak" in a)
