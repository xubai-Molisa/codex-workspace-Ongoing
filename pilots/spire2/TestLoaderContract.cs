using System;

namespace MegaCrit.Sts2.Core.Modding;

// Compile-only declaration used with the independent Godot SDK. Never included in a release build.
[AttributeUsage(AttributeTargets.Class)]
public sealed class ModInitializerAttribute(string entryPoint) : Attribute
{
    public string EntryPoint { get; } = entryPoint;
}
