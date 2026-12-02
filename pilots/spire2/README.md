# 两个《杀戮尖塔 2》模组原型

- 专注计时。F7 开始或暂停计时，Shift+F7 清零。
- 决策复盘提示。F8 循环显示四个复盘问题。

两个模组共用入口适配、覆盖层和打包脚本，各有独立程序集、配置清单和交互键。结构参考维护者的[模组模板](https://github.com/Alchyr/ModTemplate-StS2)，启动依赖沿用模板中的游戏入口约定。两项功能由工作台编写。

在本机 .NET 10 下，计时与提示逻辑通过六项检查。两个模组都用本机 GodotSharp 4.5.1 编译，零警告、零错误。这一步使用一个游戏入口属性的编译替身。本机 Steam 库中先前记录的安装已找不到对应 sts2.dll。游戏加载、游戏界面的热键和显示、正式 ZIP 待真机复验。

从仓库运行独立测试。

~~~powershell
dotnet run --project pilots/spire2/checks/Checks.csproj --artifacts-path .workbench/pilots/spire2-checks
python pilots/spire2/build.py "<GodotSharp.dll 所在目录>" .workbench/pilots/spire2 --contract-check
~~~

恢复游戏安装后，使用游戏实际的 data_sts2_windows_x86_64 目录构建两个独立 ZIP。构建需要 .NET 9 目标引用包，各 ZIP 仅包含模组自身的 JSON 与 DLL。运行脚本只写指定输出目录，安装和游戏内检查可单独进行。

~~~powershell
python pilots/spire2/build.py "<游戏安装目录>/data_sts2_windows_x86_64" .workbench/pilots/spire2-release
~~~
