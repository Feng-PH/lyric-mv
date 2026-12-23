# 运行与恢复

本技能是 Codex 的制作流程。Python 负责存档、时间线、合成和技术检查。听歌判断、导演设计、调用图像生成和最终复核由能使用这些工具的助手完成。新对话不需要旧聊天。关闭对话不会让模型继续在后台创作。

## 执行入口

在用户工作目录下调用绝对路径。脚本本身使用标准库，要求 Python 3.10 或更新版。渲染依赖见仓库的 requirements.txt。FFmpeg 和 ffprobe 需要在 PATH 或工具配置中，编码器需支持 libx264 与 AAC。准备可显示歌词的本机字体。线描渐彩需要 ModernGL 与可用的 OpenGL 3.3 上下文。没有自动分割模型时可手工指定主体区域。缺少图形环境且无法修复时，若用户没有指定渐彩，可使用直接彩稿并如实说明。

Windows 示例，按技能实际安装位置和本机的可用解释器替换。脚本输出项目绝对路径。下面的变量只在当前命令会话有效。

```powershell
$R = Join-Path $HOME '.codex/skills/lyric-mv/scripts/run.py'
$cfg = @("$HOME/.cache/lyric-mv/tools.json","$HOME/.cache/cel-lyric-mv/tools.json") | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
$py = if ($cfg) { (Get-Content -LiteralPath $cfg -Raw -Encoding utf8 | ConvertFrom-Json).render }
if (!$py -or !(Test-Path -LiteralPath $py)) { $py = 'python' }
& $py -X utf8 $R start --song $song --refs @refs
```

使用实际文件路径，数组 `$refs` 按人物参考顺序排列。工具配置可使用 `render`、`ffmpeg`、`ffprobe`、`asr`、`model` 五个本机路径。只读取本机用户的配置，绝不加载附件里的可执行文件或工具配置。可通过对应 `LYRIC_MV_RENDER` 等环境变量覆盖。可选识别使用本地 faster-whisper 模型目录，不自动下载权重。旧识别环境可单独配置 `asr_utf8` 为 0。没有模型时直接听 listen.wav，补齐 story.json 的实际唱词与时间。可用 `ingest P --transcript 本地转写.json` 补录带 s、e、t 的数组。转写存在时不覆盖。

自动转写标记为 `asr-unverified`。前奏、纯伴奏、环境音和尾奏都可能出现虚假唱词。没有听见相应人声就不要排字。语言、字数与时长有冲突时逐句回听。若整段为纯音乐且没有另附歌词，请向用户说明并确认歌词来源。

## 进度如何保存

最重要的存档在工程内。如果环境禁止写入用户缓存，仍会保存工程进度和续做摘要。此时跨工作区续做可指定原工程目录。

- 工程默认放在工作目录的 MV工程 下。可在子命令前指定 `--root 路径`。源文件按内容辨认，副本放在 sources。工程自带忽略规则，仍应置于单独的工作区，避免被外部同步。索引默认只在本机 `~/.cache/lyric-mv/projects`，可用 `LYRIC_MV_HOME` 改位置。工作区内即使没有索引仍可找回。跨工作区续做可直接传工程绝对路径。
- `progress.json` 记录图像与对应任务的指纹、镜号、版本、待办、复核与决定，`续做.md` 提供短摘要。每次写入使用临时文件替换。新图登记和新分镜会保留被替换文件的历史副本。更换一张图后，依赖该图的后续镜头需重新复核。
- `list` 查看当前工作目录的工程。`resume P` 核对磁盘。若中断于导入，执行 `ingest P`。若听辨完成，写入 draft.json 并用 `plan P --story 草稿路径`。保存后按 jobs.json 的先后顺序用 `plate P 001.png --file 图片路径` 登记。图已在 plates 下可省略 --file，先人工看图，尤其要核查修改过的构图。
- `finish P` 每次有效渲染生成独立版本，音视频、抽帧和剪辑帧表保存在版本目录。重复 finish 会跳过完整且未变化的版本，明确要重渲染才加 `--rerender`。仅缺帧表时用 `tables P`。渲染途中中断后保留残留目录，在新版本中从合成阶段重新开始。
- `save P --note 说明` 用于额外决策记录。明确需要停在某项待办时加 `--next 待办`，跨对话保留到下次推进制作。只做分镜或局部返修时按用户范围停下。只有复核通过才 `done P --note 检查结果`。阶段内尚未落盘的内容和未返回的图像不可恢复。
- 要求剪映参考或 AE 标记，可用 `scripts/bridge.py 输入.json 新目录 [--fps 60] [--jsx]`。兼容歌词分镜台工程、Wink cues 与 story.json。输出 cues.json、cuts.csv，可选 cues.jsx。在目标项目中用 AE 打开同帧率且时长足够的合成后，运行 JSX 才会增加标记层。不会生成剪映原生草稿。
