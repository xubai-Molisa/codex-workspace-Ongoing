using System;

namespace WorkbenchPractice;

public sealed class FocusClock
{
    private long elapsed;
    private long? runningSince;

    public void Toggle(long now)
    {
        if (runningSince is long started)
        {
            elapsed += now - started;
            runningSince = null;
        }
        else
        {
            runningSince = now;
        }
    }

    public void Reset() { elapsed = 0; runningSince = null; }

    public string Read(long now)
    {
        var duration = TimeSpan.FromMilliseconds(elapsed + (runningSince is long started ? now - started : 0));
        var state = runningSince.HasValue ? "计时中" : "已暂停";
        return $"{state} {(int)duration.TotalMinutes:D2}:{duration.Seconds:D2}";
    }
}

public sealed class ReviewPrompts
{
    private static readonly string[] Questions = {
        "这回合最需要防的是哪种风险？",
        "多打一张牌和保留资源，哪个更有价值？",
        "如果下一手很差，我的选择还成立吗？",
        "复盘这次选择时，我会看什么证据？"
    };
    private int index = -1;

    public string Next()
    {
        index = (index + 1) % Questions.Length;
        return Questions[index];
    }
}
