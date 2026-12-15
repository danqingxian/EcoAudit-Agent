# 初赛文档和提交包的生成与复核

[开发设计文档](../../deliverables/环评智核开发设计文档.pdf)从百花胶带两份材料引出四种审核场景。[平台设计说明](../../deliverables/Nexent平台上智能体整体设计思路及详细说明.pdf)沿同一条证据链解释团队配置和部署。成品位于 [deliverables](../../deliverables/README.md)，生成和核验过程均无需向线上团队发布配置。

## 直接使用定稿

保持仓库历史可用，包含冻结提交 `9acf8e88ef6c5b9b8df7c869dcc2ead239bd09db`。在项目根目录用已安装项目依赖的 Python 3.11 环境执行。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/submission/package.py --preflight
.\.venv\Scripts\python.exe -B -X utf8 scripts/submission/package.py
.\.venv\Scripts\python.exe -B -X utf8 scripts/submission/package.py --check
```

脚本用 Git 归档读取冻结版本的代码、公开配置、技能和语料，并按白名单加入当前定稿、界面实拍和[快速指南](guide.md)。输出为 `out/环评智核_华为ICT大赛初赛提交包/` 及同名 ZIP。参见[提交清单](../../deliverables/初赛提交清单.md)。预检在独立副本运行 189 项测试。根目录清单覆盖 278 个成员，加上清单本身共 279 个文件。

## 重新排版

只在确实需要改稿时使用独立副本。生成器会重新写入两份 Word 和 PDF。Windows 桌面需安装 Microsoft Word、微软雅黑、Calibri 与 Consolas。定稿使用 Word 2021 导出。可为排版单独准备 Python 环境，不需要改动项目的依赖文件。

```powershell
py -3.11 -m venv out/document-env
.\out\document-env\Scripts\python.exe -m pip install python-docx Pillow pypdf pypdfium2
.\out\document-env\Scripts\python.exe -B -X utf8 scripts/submission/build.py
.\out\document-env\Scripts\python.exe -B -X utf8 scripts/submission/inspect_pages.py --dpi 125
```

- [design.py](design.py) 保存材料一正文。[platform_content.py](platform_content.py) 和 [cases.py](cases.py) 分别提供材料二的配置、案例与部署说明。文件指纹取自公开清单。
- [figures.py](figures.py) 使用 Windows GDI 绘制中文矢量图。封面与正文共嵌入 9 个 EMF 对象。原片保存在 [screens](screens/)，[screens.json](screens.json) 逐一绑定其原始指纹和提交包内名称。Word 使用显示裁切，保留原始图像字节。
- [build.py](build.py) 排版并创建可点击目录。[export.ps1](export.ps1) 通过 Microsoft Word 导出 PDF。单独重排其中一本时加 `--only 1` 或 `--only 2`。换字体或换 Word 版本后要重新核对换行和分页。
- [inspect_pages.py](inspect_pages.py) 校验正文与表格字号、截图指纹、目录实际跳转、逐页标题及书签、标记残留和 19 个完整配置与语料指纹。两册预览输出到 `out/stage5/preview1` 和 `preview2`，统计保存到 `out/stage5/layout.json`。用 `--dpi 0` 可跳过渲染。逐页查看图中标签、截图、行尾和跨页位置后再打包。

## 如何复查截图

第 07 目录按顺序附十张本机实拍。两册正文嵌入其中九张，另附审批入口的完整画面。第 02 至 06 张来自材料工作台调用 V11 的独立任务，第 10 张是 Nexent 平台登录入口。问答由工作台呈现，原生控制台登录后的对话界面未收录。计时、检索和原件判定沿用冻结实测摘要，截图重拍的批次和重试情况另见[快速指南](guide.md)。本阶段无须重新上传任何企业原件或修改知识库。
