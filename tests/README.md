# 测试

开发测试依赖与生产插件独立；安装插件不需要安装 Playwright 或 pytest。

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt
.venv/Scripts/python -m pytest tests/test_member_policy.py -q
```

浏览器测试在 Windows 优先使用已安装的 Edge，否则需安装 Playwright Chromium：

```powershell
.venv/Scripts/python -m playwright install chromium
.venv/Scripts/python -m pytest -q
```

后端测试使用真实 Quart 请求上下文与临时文件读写，模拟 AstrBot 事件、框架导入边界和数据库查询结果。覆盖名单优先级、空白名单、跨群及成员隔离、插件开关、适用平台、额度继承/移除、0/-1/临界值、两个钩子、统计行显示、旧数据兼容、配置备份恢复、保存与重置。

浏览器测试使用真实浏览器及本地模拟的 Plugin Page bridge，验证编辑、保存、重开、删除、取消、无效输入、加载失败保护和手机宽度布局，并在 `test-results/` 保存页面截图。

测试不连接真实 QQ、不调用 LLM、不验证 AstrBot 数据库归因准确性或真实 Plugin Page 权限。部署后建议在测试群分别验证：黑名单拒绝、白名单外拒绝、白名单内正常访问、个人额度 0 拒绝、相同用户在另一群的不同额度以及重启后规则保留。
