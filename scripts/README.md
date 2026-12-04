# Media Core 工具脚本

在仓库根目录运行以下命令，用 Python 标准库生成一份新的分享包。已有同名文件时请换一个输出名。

```sh
python scripts/package_media_core.py "../Media Core.zip"
```

解压后打开 `Media Core/index.html`。压缩包包含项目说明、演示、四个完整技能和 MCP 手册。仓库历史案例和工作数据留在原处。发布前检查技能目录中的文件，避免放入私有材料。若新增资源格式，同步更新打包脚本的扩展名列表。

[分析脚本目录](analysis/README.md) · [项目首页](../index.html)

## 更新在线页面

GitHub Pages 从 `main` 的 `docs/` 发布。首页源文件是 `docs/index.html`，仓库根目录的 `index.html` 由脚本生成，其链接会从 GitHub 文件预览打开实际站点。修改首页、仓库根目录的演示或 `skills/` 下的网页手册后，在仓库根目录运行以下命令，并提交源文件和生成文件。

```sh
python scripts/sync_media_core_pages.py
```
