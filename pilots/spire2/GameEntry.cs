using System;
using Godot;
using MegaCrit.Sts2.Core.Modding;

namespace WorkbenchPractice;

[ModInitializer(nameof(Initialize))]
public static class GameEntry
{
    public static void Initialize() => Callable.From(Install).CallDeferred();

    private static void Install()
    {
        if (Engine.GetMainLoop() is not SceneTree tree)
            return;

#if FOCUS_CLOCK
        const string id = "WorkbenchFocusClock";
        const Key key = Key.F7;
        const float height = 48;
        var clock = new FocusClock();
        string Display(bool pressed)
        {
            var now = (long)Time.GetTicksMsec();
            if (pressed)
            {
                if (Input.IsKeyPressed(Key.Shift))
                    clock.Reset();
                else
                    clock.Toggle(now);
            }
            return $"F7 计时 / Shift+F7 清零    {clock.Read(now)}";
        }
#else
        const string id = "WorkbenchReviewPrompts";
        const Key key = Key.F8;
        const float height = 76;
        var prompts = new ReviewPrompts();
        var prompt = "";
        string Display(bool pressed)
        {
            if (pressed)
                prompt = prompts.Next();
            return prompt.Length == 0 ? "F8 显示复盘问题" : $"F8 换题    {prompt}";
        }
#endif

        if (tree.Root.GetNodeOrNull<CanvasLayer>(id) != null)
            return;
        var layer = new CanvasLayer { Name = id, Layer = 90 };
        var label = new Label { Position = new Vector2(14, height), MouseFilter = Control.MouseFilterEnum.Ignore };
        label.AddThemeColorOverride("font_shadow_color", Colors.Black);
        label.AddThemeConstantOverride("shadow_offset_x", 2);
        label.AddThemeConstantOverride("shadow_offset_y", 2);
        layer.AddChild(label);
        tree.Root.AddChild(layer);
        var held = false;
        void Update()
        {
            bool down = Input.IsKeyPressed(key);
            string shown = Display(down && !held);
            if (label.Text != shown)
                label.Text = shown;
            held = down;
        }
        tree.ProcessFrame += Update;
        layer.TreeExiting += () => tree.ProcessFrame -= Update;
        GD.Print($"[{id}] Ready");
    }
}
