using System;
using System.Linq;
using WorkbenchPractice;

static void Require(bool passed) { if (!passed) throw new Exception("Practice checks failed"); }

var clock = new FocusClock();
Require(clock.Read(3000).EndsWith("00:00"));
clock.Toggle(3000);
Require(clock.Read(63000).EndsWith("01:00"));
clock.Toggle(65000);
Require(clock.Read(100000).EndsWith("01:02"));
clock.Toggle(100000);
Require(clock.Read(102000).EndsWith("01:04"));
clock.Reset();
Require(clock.Read(103000).EndsWith("00:00"));
var prompts = new ReviewPrompts();
var cycle = Enumerable.Range(0, 4).Select(_ => prompts.Next()).ToArray();
Require(cycle.Distinct().Count() == 4 && prompts.Next() == cycle[0]);
Console.WriteLine("6 checks passed");
