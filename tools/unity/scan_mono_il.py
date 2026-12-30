#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scan_mono_il.py -- 通用 Unity Mono 程序集静态 IL 审计与 BepInEx/Harmony 反射契约门禁。

设计目标（纯 Python 3 标准库 + Windows PowerShell 调本地 Mono.Cecil.dll；离线单测可直读 JSON）：
  1. `scan`：对任意 Unity Mono DLL（默认 `Assembly-CSharp.dll`）做全类型（含嵌套类、协程状态机、Lambda）、
     全方法、全 `ldstr` 静态污点追踪与 100% 会计核平，输出 UI 硬编码候选、可选本地化调用缺失键、
     可选场景静态文本 vs C# 运行时覆写交叉清单，以及 ASCII 清洗正则（截断 CJK 存档/角色名）告警；
     支持 `--baseline-manifest` + `--fail-on-drift`（退出码 `2`）检测版本更新引入的新 UI 串。
  2. `verify-plugin`（第 1 层确定性硬门禁，错误即退出码 `2`）：解析 BepInEx/Harmony C# 插件源码中的
     `[HarmonyPatch]`、`PatchMethod(...)` 与 `AccessTools.TypeByName/Field/Property/Method`，
     直接对照目标游戏 `Managed/*.dll` 真实元数据校验类型/成员存在性与方法重载歧义，
     拦截编译通过但运行时静默为 `null` 的反射字段拼错，并附 `.cctor()` 早触发软告警。
  3. `disasm` / `callers`：一键按 `Type` 或 `Type.Method` 精确反汇编 IL 或反查所有调用方，
     替代容易受 PowerShell 引号转义影响的临时脚本。

硬软门禁边界：
  - `verify-plugin` 中“目标类型/方法/显式解析成员缺失、未消歧重载、参数个数不匹配”为 100% 客观元数据错误，
    返回退出码 `2` 硬阻断；无法静态确定接收者类型时静默跳过，绝不凭猜报错。
  - `scan` 中 UI 候选、ASCII 清洗正则与 `verify-plugin` 中 `.cctor()` 早触发提示属第 2 层软告警，
    不替代人工判断（仅在显式开启 `--fail-on-drift` 且存在基线清单未登记的新高危 UI 串时退码 `2`）。
"""

from __future__ import annotations

import argparse
import bisect
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

GATE_EXIT_CODE = 2

# ---------------------------------------------------------------------------
# Embedded C# Mono.Cecil static probe (generic across any Unity Mono game)
# ---------------------------------------------------------------------------

CSHARP_MONO_PROBE = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using Mono.Cecil;
using Mono.Cecil.Cil;

public static class SharedMonoILProbe
{
    private static readonly HashSet<string> PropagatingCalls = new HashSet<string>(StringComparer.Ordinal)
    {
        "System.String::Concat",
        "System.String::Format",
        "System.String::Join",
        "System.String::Replace",
        "System.String::Trim",
        "System.String::TrimStart",
        "System.String::TrimEnd",
        "System.String::ToLower",
        "System.String::ToLowerInvariant",
        "System.String::ToUpper",
        "System.String::ToUpperInvariant",
        "System.String::Substring",
        "System.String::PadLeft",
        "System.String::PadRight",
        "System.String::Insert",
        "System.String::Remove",
        "System.Text.StringBuilder::Append",
        "System.Text.StringBuilder::AppendLine",
        "System.Text.StringBuilder::AppendFormat",
        "System.Text.StringBuilder::Insert",
        "System.Text.StringBuilder::Replace",
        "System.Text.StringBuilder::ToString",
    };

    private static bool IsDefaultUiSinkMember(string declaringType, string memberName, HashSet<string> extraSinks)
    {
        string dt = declaringType ?? "";
        string mn = memberName ?? "";
        if (extraSinks != null && extraSinks.Count > 0)
        {
            if (extraSinks.Contains(dt + "::" + mn) || extraSinks.Contains(dt) || extraSinks.Contains(mn))
                return true;
        }
        if (mn == "set_text" || mn == "SetText" || mn == "set_tooltip" || mn == "set_tooltipText" ||
            mn == "SetTooltip" || mn == "SetLabel" || mn == "SetTitle" || mn == "SetHeader" ||
            mn == "SetContent" || mn == "SetSubtitle" || mn == "SetDescription")
            return true;
        if (dt == "TMPro.TMP_Text" || dt == "TMPro.TextMeshProUGUI" || dt == "TMPro.TextMeshPro" ||
            dt == "TMPro.TMP_Dropdown" || dt == "TMPro.TMP_Dropdown/OptionData" ||
            dt == "UnityEngine.UI.Text" || dt == "UnityEngine.UI.Dropdown/OptionData" ||
            dt == "UnityEngine.GUIContent")
            return true;
        if ((dt == "UnityEngine.GUI" || dt == "UnityEngine.GUILayout") &&
            (mn == "Label" || mn == "Button" || mn == "Box" || mn == "Toggle" || mn == "Window" || mn == "TextField"))
            return true;
        if (dt.EndsWith("PopupMenu", StringComparison.Ordinal) && (mn.StartsWith("Show", StringComparison.Ordinal) || mn == "ResetPopup"))
            return true;
        if (dt.EndsWith("Tooltip", StringComparison.Ordinal) || dt.EndsWith("Tooltippable", StringComparison.Ordinal))
            return true;
        if (mn == "header" || mn == "title" || mn == "subtitle" || mn == "label" ||
            mn == "nameText" || mn == "description" || mn == "textField" || mn == "tooltip" ||
            mn == "tooltipText" || mn == "text")
            return true;
        return false;
    }

    private static bool IsLogOrDebugSink(string declaringType, string memberName)
    {
        string dt = declaringType ?? "";
        string mn = memberName ?? "";
        if (dt == "UnityEngine.Debug" || dt.EndsWith(".Logger", StringComparison.Ordinal) || dt == "LogManager")
            return true;
        if (mn == "Log" || mn == "LogWarning" || mn == "LogError" || mn == "LogException" ||
            mn == "LogFormat" || mn == "LogWarningFormat" || mn == "LogErrorFormat" ||
            mn == "Assert" || mn == "Print")
            return true;
        if (dt.EndsWith("Exception", StringComparison.Ordinal) && mn == ".ctor")
            return true;
        return false;
    }

    private static string FormatTypeName(TypeReference tr)
    {
        return tr == null ? "void" : tr.FullName;
    }

    private static string FormatMethodSig(MethodDefinition m)
    {
        var sb = new StringBuilder();
        if (m.IsPublic) sb.Append("public ");
        else if (m.IsPrivate) sb.Append("private ");
        else if (m.IsFamily) sb.Append("protected ");
        else if (m.IsAssembly) sb.Append("internal ");
        else if (m.IsFamilyOrAssembly) sb.Append("protected internal ");
        if (m.IsStatic) sb.Append("static ");
        sb.Append(FormatTypeName(m.ReturnType));
        sb.Append(" ");
        sb.Append(m.Name);
        sb.Append("(");
        for (int i = 0; i < m.Parameters.Count; i++)
        {
            if (i > 0) sb.Append(", ");
            var p = m.Parameters[i];
            if (p.IsOut) sb.Append("out ");
            else if (p.ParameterType.IsByReference) sb.Append("ref ");
            sb.Append(FormatTypeName(p.ParameterType));
            sb.Append(" ");
            sb.Append(p.Name);
        }
        sb.Append(")");
        return sb.ToString();
    }

    private static string MethodKey(MethodReference m)
    {
        if (m == null) return "";
        var sb = new StringBuilder();
        sb.Append(m.DeclaringType != null ? m.DeclaringType.FullName : "");
        sb.Append("::");
        sb.Append(m.Name);
        sb.Append("(");
        for (int i = 0; i < m.Parameters.Count; i++)
        {
            if (i > 0) sb.Append(",");
            sb.Append(m.Parameters[i].ParameterType.FullName);
        }
        sb.Append(")");
        return sb.ToString();
    }

    private static string RootTypeName(TypeDefinition t)
    {
        var cur = t;
        while (cur.DeclaringType != null) cur = cur.DeclaringType;
        return cur.FullName;
    }

    private static string EscapeShort(string s)
    {
        if (s == null) return "";
        var sb = new StringBuilder();
        foreach (char c in s)
        {
            if (c == '\n') sb.Append("\\n");
            else if (c == '\r') sb.Append("\\r");
            else if (c == '\t') sb.Append("\\t");
            else if (c == '\\') sb.Append("\\\\");
            else if (c == '"') sb.Append("\\\"");
            else sb.Append(c);
        }
        return sb.ToString();
    }

    private static string FormatOperand(object op)
    {
        if (op == null) return "";
        string s = op as string;
        if (s != null) return "\"" + EscapeShort(s) + "\"";
        MethodReference mr = op as MethodReference;
        if (mr != null) return (mr.DeclaringType != null ? mr.DeclaringType.FullName : "") + "::" + mr.Name + "(" + string.Join(",", mr.Parameters.Select(p => p.ParameterType.Name)) + ")";
        FieldReference fr = op as FieldReference;
        if (fr != null) return (fr.DeclaringType != null ? fr.DeclaringType.FullName : "") + "::" + fr.Name;
        TypeReference tr = op as TypeReference;
        if (tr != null) return tr.FullName;
        Instruction ins = op as Instruction;
        if (ins != null) return string.Format("IL_{0:x4}", ins.Offset);
        VariableDefinition vd = op as VariableDefinition;
        if (vd != null) return "V_" + vd.Index;
        ParameterDefinition pd = op as ParameterDefinition;
        if (pd != null) return "arg_" + pd.Index + "(" + pd.Name + ")";
        return op.ToString();
    }

    private static string JsonStr(string s)
    {
        if (s == null) return "null";
        var sb = new StringBuilder(s.Length + 4);
        sb.Append('"');
        foreach (char c in s)
        {
            switch (c)
            {
                case '"': sb.Append("\\\""); break;
                case '\\': sb.Append("\\\\"); break;
                case '\b': sb.Append("\\b"); break;
                case '\f': sb.Append("\\f"); break;
                case '\n': sb.Append("\\n"); break;
                case '\r': sb.Append("\\r"); break;
                case '\t': sb.Append("\\t"); break;
                default:
                    if (c < 0x20) sb.AppendFormat("\\u{0:x4}", (int)c);
                    else sb.Append(c);
                    break;
            }
        }
        sb.Append('"');
        return sb.ToString();
    }

    private static int GetLocalIndex(Instruction ins, bool isStore)
    {
        var code = ins.OpCode.Code;
        if (isStore)
        {
            if (code == Code.Stloc_0) return 0;
            if (code == Code.Stloc_1) return 1;
            if (code == Code.Stloc_2) return 2;
            if (code == Code.Stloc_3) return 3;
            if (code == Code.Stloc || code == Code.Stloc_S)
            {
                VariableDefinition vd = ins.Operand as VariableDefinition;
                if (vd != null) return vd.Index;
                if (ins.Operand is int) return (int)ins.Operand;
            }
            return -1;
        }
        else
        {
            if (code == Code.Ldloc_0) return 0;
            if (code == Code.Ldloc_1) return 1;
            if (code == Code.Ldloc_2) return 2;
            if (code == Code.Ldloc_3) return 3;
            if (code == Code.Ldloc || code == Code.Ldloc_S || code == Code.Ldloca || code == Code.Ldloca_S)
            {
                VariableDefinition vd = ins.Operand as VariableDefinition;
                if (vd != null) return vd.Index;
                if (ins.Operand is int) return (int)ins.Operand;
            }
            return -1;
        }
    }

    private static int? GetConstInt(Instruction ins)
    {
        switch (ins.OpCode.Code)
        {
            case Code.Ldc_I4_M1: return -1;
            case Code.Ldc_I4_0: return 0;
            case Code.Ldc_I4_1: return 1;
            case Code.Ldc_I4_2: return 2;
            case Code.Ldc_I4_3: return 3;
            case Code.Ldc_I4_4: return 4;
            case Code.Ldc_I4_5: return 5;
            case Code.Ldc_I4_6: return 6;
            case Code.Ldc_I4_7: return 7;
            case Code.Ldc_I4_8: return 8;
            case Code.Ldc_I4_S: return Convert.ToInt32(ins.Operand);
            case Code.Ldc_I4: return Convert.ToInt32(ins.Operand);
            default: return null;
        }
    }

    private static int ComputePopCount(Instruction ins, MethodDefinition curMethod)
    {
        var op = ins.OpCode;
        switch (op.StackBehaviourPop)
        {
            case StackBehaviour.Pop0: return 0;
            case StackBehaviour.Pop1:
            case StackBehaviour.Popi:
            case StackBehaviour.Popref: return 1;
            case StackBehaviour.Pop1_pop1:
            case StackBehaviour.Popi_pop1:
            case StackBehaviour.Popi_popi:
            case StackBehaviour.Popi_popi8:
            case StackBehaviour.Popi_popr4:
            case StackBehaviour.Popi_popr8:
            case StackBehaviour.Popref_pop1:
            case StackBehaviour.Popref_popi: return 2;
            case StackBehaviour.Popi_popi_popi:
            case StackBehaviour.Popref_popi_popi:
            case StackBehaviour.Popref_popi_popi8:
            case StackBehaviour.Popref_popi_popr4:
            case StackBehaviour.Popref_popi_popr8:
            case StackBehaviour.Popref_popi_popref: return 3;
            case StackBehaviour.Varpop:
                if (op.Code == Code.Ret)
                    return curMethod.ReturnType.FullName == "System.Void" ? 0 : 1;
                IMethodSignature ms = ins.Operand as IMethodSignature;
                if (ms != null)
                {
                    int c = ms.Parameters.Count;
                    if (ms.HasThis && op.Code != Code.Newobj) c++;
                    return c;
                }
                return 0;
            default: return 0;
        }
    }

    private static int ComputePushCount(Instruction ins)
    {
        var op = ins.OpCode;
        switch (op.StackBehaviourPush)
        {
            case StackBehaviour.Push0: return 0;
            case StackBehaviour.Push1:
            case StackBehaviour.Pushi:
            case StackBehaviour.Pushi8:
            case StackBehaviour.Pushr4:
            case StackBehaviour.Pushr8:
            case StackBehaviour.Pushref: return 1;
            case StackBehaviour.Push1_push1: return 2;
            case StackBehaviour.Varpush:
                IMethodSignature ms = ins.Operand as IMethodSignature;
                if (ms != null)
                    return ms.ReturnType.FullName == "System.Void" ? 0 : 1;
                return 0;
            default: return 0;
        }
    }

    private static List<string> TraceTaintSinks(MethodDefinition m, int startIdx)
    {
        var sinks = new List<string>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        var instrs = m.Body.Instructions;
        var taintedLocals = new HashSet<int>();
        var taintedFields = new HashSet<string>(StringComparer.Ordinal);
        var stack = new List<bool>();
        stack.Add(true);

        for (int pass = 0; pass < 2; pass++)
        {
            if (pass == 1)
            {
                if (taintedLocals.Count == 0 && taintedFields.Count == 0) break;
                stack.Clear();
            }
            int begin = (pass == 0) ? startIdx + 1 : 0;
            for (int i = begin; i < instrs.Count; i++)
            {
                var ins = instrs[i];
                var code = ins.OpCode.Code;

                if (pass == 1 && i == startIdx)
                {
                    stack.Add(true);
                    continue;
                }
                if (code == Code.Dup)
                {
                    bool top = stack.Count > 0 && stack[stack.Count - 1];
                    stack.Add(top);
                    continue;
                }
                int stLoc = GetLocalIndex(ins, true);
                if (stLoc >= 0)
                {
                    bool val = false;
                    if (stack.Count > 0) { val = stack[stack.Count - 1]; stack.RemoveAt(stack.Count - 1); }
                    if (val) taintedLocals.Add(stLoc);
                    continue;
                }
                int ldLoc = GetLocalIndex(ins, false);
                if (ldLoc >= 0)
                {
                    stack.Add(taintedLocals.Contains(ldLoc));
                    continue;
                }
                if (code == Code.Stfld || code == Code.Stsfld)
                {
                    int pops = (code == Code.Stfld) ? 2 : 1;
                    bool valTainted = stack.Count > 0 && stack[stack.Count - 1];
                    for (int p = 0; p < pops && stack.Count > 0; p++) stack.RemoveAt(stack.Count - 1);
                    FieldReference fr = ins.Operand as FieldReference;
                    if (valTainted && fr != null)
                    {
                        string fk = (fr.DeclaringType != null ? fr.DeclaringType.FullName : "") + "::" + fr.Name;
                        taintedFields.Add(fk);
                        string sk = "STFLD " + fk;
                        if (seen.Add(sk)) sinks.Add(sk);
                    }
                    continue;
                }
                if (code == Code.Ldfld || code == Code.Ldsfld || code == Code.Ldflda || code == Code.Ldsflda)
                {
                    if ((code == Code.Ldfld || code == Code.Ldflda) && stack.Count > 0)
                        stack.RemoveAt(stack.Count - 1);
                    bool isT = false;
                    FieldReference fr = ins.Operand as FieldReference;
                    if (fr != null)
                    {
                        string fk = (fr.DeclaringType != null ? fr.DeclaringType.FullName : "") + "::" + fr.Name;
                        isT = taintedFields.Contains(fk);
                    }
                    stack.Add(isT);
                    continue;
                }
                if (code == Code.Stelem_Ref || code == Code.Stelem_Any)
                {
                    bool valT = stack.Count >= 1 && stack[stack.Count - 1];
                    for (int p = 0; p < 3 && stack.Count > 0; p++) stack.RemoveAt(stack.Count - 1);
                    if (valT && stack.Count > 0)
                    {
                        stack[stack.Count - 1] = true;
                        if (stack.Count >= 2) stack[stack.Count - 2] = true;
                    }
                    continue;
                }
                if (code == Code.Call || code == Code.Callvirt || code == Code.Newobj)
                {
                    int pops = ComputePopCount(ins, m);
                    int pushes = ComputePushCount(ins);
                    bool anyTainted = false;
                    bool recvTainted = false;
                    int baseIdx = Math.Max(0, stack.Count - pops);
                    for (int k = baseIdx; k < stack.Count; k++)
                    {
                        if (stack[k])
                        {
                            anyTainted = true;
                            if (k == baseIdx) recvTainted = true;
                        }
                    }
                    for (int p = 0; p < pops && stack.Count > 0; p++) stack.RemoveAt(stack.Count - 1);

                    bool pushTainted = false;
                    MethodReference mr = ins.Operand as MethodReference;
                    if (anyTainted && mr != null)
                    {
                        string dt = mr.DeclaringType != null ? mr.DeclaringType.FullName : "";
                        string mk = dt + "::" + mr.Name;
                        string fullCall = mk + "(" + string.Join(",", mr.Parameters.Select(p => p.ParameterType.Name)) + ")";

                        if (PropagatingCalls.Contains(mk) || (dt.StartsWith("System.Collections.Generic.List`1", StringComparison.Ordinal) && mr.Name == "Add"))
                        {
                            pushTainted = true;
                            if ((dt == "System.Text.StringBuilder" || dt.StartsWith("System.Collections.Generic.List`1", StringComparison.Ordinal)) && !recvTainted)
                            {
                                for (int back = i - 1; back >= Math.Max(0, i - 8); back--)
                                {
                                    int loc = GetLocalIndex(instrs[back], false);
                                    if (loc >= 0) { taintedLocals.Add(loc); break; }
                                }
                            }
                        }
                        else
                        {
                            string sk = "CALL " + fullCall;
                            if (seen.Add(sk)) sinks.Add(sk);
                            if (mr.ReturnType.FullName == "System.String")
                                pushTainted = true;
                        }
                    }
                    for (int p = 0; p < pushes; p++) stack.Add(pushTainted);
                    continue;
                }
                if (code == Code.Ret)
                {
                    bool valT = stack.Count > 0 && stack[stack.Count - 1];
                    if (valT && m.ReturnType.FullName != "System.Void")
                    {
                        if (seen.Add("RET " + m.ReturnType.FullName))
                            sinks.Add("RET " + m.ReturnType.FullName);
                    }
                    stack.Clear();
                    continue;
                }

                int gPops = ComputePopCount(ins, m);
                int gPushes = ComputePushCount(ins);
                bool poppedT = false;
                for (int p = 0; p < gPops && stack.Count > 0; p++)
                {
                    if (stack[stack.Count - 1]) poppedT = true;
                    stack.RemoveAt(stack.Count - 1);
                }
                for (int p = 0; p < gPushes; p++)
                {
                    bool keep = poppedT && (code == Code.Box || code == Code.Castclass || code == Code.Isinst || code == Code.Unbox_Any);
                    stack.Add(keep);
                }
            }
        }
        return sinks;
    }

    private static void CollectTypes(TypeDefinition t, List<TypeDefinition> list)
    {
        list.Add(t);
        foreach (var n in t.NestedTypes) CollectTypes(n, list);
    }

    private static bool IsNonTrivialCctor(TypeDefinition t)
    {
        string selfNs = t.Namespace ?? "";
        if (selfNs.StartsWith("System", StringComparison.Ordinal) ||
            selfNs.StartsWith("UnityEngine", StringComparison.Ordinal) ||
            selfNs.StartsWith("TMPro", StringComparison.Ordinal))
        {
            return false;
        }
        foreach (var m in t.Methods)
        {
            if (m.Name != ".cctor" || !m.HasBody) continue;
            foreach (var ins in m.Body.Instructions)
            {
                var c = ins.OpCode.Code;
                if (c == Code.Call || c == Code.Callvirt || c == Code.Newobj)
                {
                    MethodReference mr = ins.Operand as MethodReference;
                    if (mr == null) continue;
                    string dt = mr.DeclaringType != null ? mr.DeclaringType.FullName : "";
                    // Pure BCL container/regex/string/value init is typically harmless; game-type calls/field loads are risky.
                    if (!dt.StartsWith("System.", StringComparison.Ordinal) &&
                        !dt.StartsWith("UnityEngine.Color", StringComparison.Ordinal) &&
                        !dt.StartsWith("UnityEngine.Vector", StringComparison.Ordinal) &&
                        !dt.StartsWith("UnityEngine.Rect", StringComparison.Ordinal))
                    {
                        return true;
                    }
                }
                else if (c == Code.Ldsfld)
                {
                    FieldReference fr = ins.Operand as FieldReference;
                    if (fr != null && fr.DeclaringType != null)
                    {
                        string dt = fr.DeclaringType.FullName;
                        if (dt != t.FullName && !dt.StartsWith("System.", StringComparison.Ordinal) && !dt.StartsWith("UnityEngine.", StringComparison.Ordinal))
                            return true;
                    }
                }
            }
        }
        return false;
    }

    public static void Disasm(string dllPath, string pattern, string outPath)
    {
        var asm = AssemblyDefinition.ReadAssembly(dllPath);
        var types = new List<TypeDefinition>();
        foreach (var t in asm.MainModule.Types) CollectTypes(t, types);

        var patterns = pattern.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries)
            .Select(p => p.Trim())
            .Where(p => p.Length > 0)
            .ToArray();

        var sb = new StringBuilder();
        foreach (var rawPat in patterns)
        {
            string typePat = rawPat;
            string methodPat = null;
            int sepIdx = rawPat.IndexOf("::", StringComparison.Ordinal);
            if (sepIdx > 0)
            {
                typePat = rawPat.Substring(0, sepIdx);
                methodPat = rawPat.Substring(sepIdx + 2);
            }
            else
            {
                int dotIdx = rawPat.LastIndexOf('.');
                if (dotIdx > 0 && !types.Any(t =>
                    t.FullName.Equals(rawPat, StringComparison.OrdinalIgnoreCase) ||
                    t.FullName.Replace('/', '.').Equals(rawPat, StringComparison.OrdinalIgnoreCase)))
                {
                    typePat = rawPat.Substring(0, dotIdx);
                    methodPat = rawPat.Substring(dotIdx + 1);
                }
            }

            foreach (var t in types)
            {
                string dottedFull = t.FullName.Replace('/', '.');
                if (t.FullName.IndexOf(typePat, StringComparison.OrdinalIgnoreCase) < 0 &&
                    dottedFull.IndexOf(typePat, StringComparison.OrdinalIgnoreCase) < 0) continue;
                foreach (var m in t.Methods)
                {
                    if (methodPat != null && m.Name.IndexOf(methodPat, StringComparison.OrdinalIgnoreCase) < 0) continue;
                    sb.AppendLine("============================================================");
                    sb.AppendLine(t.FullName + " :: " + FormatMethodSig(m));
                    if (!m.HasBody)
                    {
                        sb.AppendLine("  <no body>");
                        continue;
                    }
                    foreach (var ins in m.Body.Instructions)
                    {
                        sb.AppendFormat("  IL_{0:x4}: {1,-12} {2}", ins.Offset, ins.OpCode.Name, FormatOperand(ins.Operand));
                        sb.AppendLine();
                    }
                }
            }
        }
        File.WriteAllText(outPath, sb.ToString(), new UTF8Encoding(false));
    }

    public static void ExtractMetadata(string dllListFile, string outJsonPath)
    {
        var dllPaths = File.ReadAllLines(dllListFile, Encoding.UTF8)
            .Select(l => l.Trim())
            .Where(l => l.Length > 0 && File.Exists(l))
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .ToList();

        var typeEntries = new List<string>();
        var seenTypes = new HashSet<string>(StringComparer.Ordinal);
        var loadedAsmNames = new List<string>();

        foreach (var dllPath in dllPaths)
        {
            AssemblyDefinition asm;
            try
            {
                asm = AssemblyDefinition.ReadAssembly(dllPath);
            }
            catch
            {
                continue;
            }
            string asmName = Path.GetFileName(dllPath);
            loadedAsmNames.Add(asmName);

            var allTypes = new List<TypeDefinition>();
            foreach (var t in asm.MainModule.Types) CollectTypes(t, allTypes);

            foreach (var t in allTypes)
            {
                if (t.FullName == "<Module>") continue;
                if (!seenTypes.Add(t.FullName)) continue;

                string baseType = t.BaseType != null ? t.BaseType.FullName : "";
                bool riskyCctor = IsNonTrivialCctor(t);

                var fieldsJson = new List<string>();
                foreach (var f in t.Fields)
                {
                    fieldsJson.Add(
                        "{\"name\":" + JsonStr(f.Name) +
                        ",\"type\":" + JsonStr(f.FieldType != null ? f.FieldType.FullName : "") +
                        ",\"is_static\":" + (f.IsStatic ? "true" : "false") + "}"
                    );
                }

                var propsJson = new List<string>();
                foreach (var p in t.Properties)
                {
                    bool isStatic = (p.GetMethod != null && p.GetMethod.IsStatic) || (p.SetMethod != null && p.SetMethod.IsStatic);
                    propsJson.Add(
                        "{\"name\":" + JsonStr(p.Name) +
                        ",\"type\":" + JsonStr(p.PropertyType != null ? p.PropertyType.FullName : "") +
                        ",\"has_get\":" + (p.GetMethod != null ? "true" : "false") +
                        ",\"has_set\":" + (p.SetMethod != null ? "true" : "false") +
                        ",\"is_static\":" + (isStatic ? "true" : "false") + "}"
                    );
                }

                var methodsJson = new List<string>();
                foreach (var m in t.Methods)
                {
                    var pItems = new List<string>();
                    foreach (var p in m.Parameters)
                    {
                        pItems.Add("{\"name\":" + JsonStr(p.Name) + ",\"type\":" + JsonStr(p.ParameterType != null ? p.ParameterType.FullName : "") + "}");
                    }
                    var gpItems = new List<string>();
                    foreach (var gp in m.GenericParameters)
                    {
                        gpItems.Add(JsonStr(gp.Name));
                    }
                    methodsJson.Add(
                        "{\"name\":" + JsonStr(m.Name) +
                        ",\"is_static\":" + (m.IsStatic ? "true" : "false") +
                        ",\"is_generic\":" + (m.HasGenericParameters ? "true" : "false") +
                        ",\"generic_arity\":" + m.GenericParameters.Count +
                        ",\"generic_params\":[" + string.Join(",", gpItems) + "]" +
                        ",\"return_type\":" + JsonStr(m.ReturnType != null ? m.ReturnType.FullName : "System.Void") +
                        ",\"params\":[" + string.Join(",", pItems) + "]}"
                    );
                }

                var nestedJson = new List<string>();
                foreach (var n in t.NestedTypes)
                    nestedJson.Add(JsonStr(n.Name));

                var typeGpJson = new List<string>();
                foreach (var gp in t.GenericParameters)
                    typeGpJson.Add(JsonStr(gp.Name));

                typeEntries.Add(
                    "{" +
                    "\"assembly\":" + JsonStr(asmName) + "," +
                    "\"full_name\":" + JsonStr(t.FullName) + "," +
                    "\"name\":" + JsonStr(t.Name) + "," +
                    "\"namespace\":" + JsonStr(t.Namespace ?? "") + "," +
                    "\"base_type\":" + JsonStr(baseType) + "," +
                    "\"is_interface\":" + (t.IsInterface ? "true" : "false") + "," +
                    "\"generic_params\":[" + string.Join(",", typeGpJson) + "]," +
                    "\"has_non_trivial_cctor\":" + (riskyCctor ? "true" : "false") + "," +
                    "\"nested_types\":[" + string.Join(",", nestedJson) + "]," +
                    "\"fields\":[" + string.Join(",", fieldsJson) + "]," +
                    "\"properties\":[" + string.Join(",", propsJson) + "]," +
                    "\"methods\":[" + string.Join(",", methodsJson) + "]" +
                    "}"
                );
            }
        }

        using (var sw = new StreamWriter(outJsonPath, false, new UTF8Encoding(false)))
        {
            sw.WriteLine("{");
            sw.WriteLine("  \"schema_version\": 1,");
            sw.WriteLine("  \"assemblies\": [" + string.Join(", ", loadedAsmNames.Select(JsonStr)) + "],");
            sw.WriteLine("  \"types\": [");
            for (int i = 0; i < typeEntries.Count; i++)
                sw.WriteLine("    " + typeEntries[i] + (i + 1 < typeEntries.Count ? "," : ""));
            sw.WriteLine("  ]");
            sw.WriteLine("}");
        }
    }

    public static void ExtractAll(string dllPath, string extraSinksRaw, string locMethodsRaw, string outJsonPath)
    {
        var extraSinks = new HashSet<string>(
            (extraSinksRaw ?? "").Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries).Select(x => x.Trim()),
            StringComparer.Ordinal
        );
        var locMethods = new HashSet<string>(
            (locMethodsRaw ?? "").Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries).Select(x => x.Trim()),
            StringComparer.Ordinal
        );

        var asm = AssemblyDefinition.ReadAssembly(dllPath);
        var allTypes = new List<TypeDefinition>();
        foreach (var t in asm.MainModule.Types) CollectTypes(t, allTypes);

        int totalMethods = 0;
        int methodsWithBody = 0;
        int methodsWithLdstr = 0;
        int totalLdstr = 0;

        var callersMap = new Dictionary<string, HashSet<string>>(StringComparer.Ordinal);
        var ldstrItems = new List<string>();
        var locCallItems = new List<string>();
        var uiSinkItems = new List<string>();

        foreach (var t in allTypes)
        {
            string rootType = RootTypeName(t);
            string baseType = t.BaseType != null ? t.BaseType.FullName : "";

            foreach (var m in t.Methods)
            {
                totalMethods++;
                if (!m.HasBody) continue;
                methodsWithBody++;

                var instrs = m.Body.Instructions;
                string mSig = FormatMethodSig(m);
                string callerKey = t.FullName + "::" + m.Name;
                string mKey = MethodKey(m);

                var methodUiSinks = new HashSet<string>(StringComparer.Ordinal);
                var methodLogSinks = new HashSet<string>(StringComparer.Ordinal);
                bool hasLdstr = false;

                for (int i = 0; i < instrs.Count; i++)
                {
                    var ins = instrs[i];
                    var code = ins.OpCode.Code;

                    if (code == Code.Call || code == Code.Callvirt || code == Code.Newobj)
                    {
                        MethodReference mr = ins.Operand as MethodReference;
                        if (mr != null)
                        {
                            string dt = mr.DeclaringType != null ? mr.DeclaringType.FullName : "";
                            string targetKey = MethodKey(mr);
                            HashSet<string> cset;
                            if (!callersMap.TryGetValue(targetKey, out cset))
                            {
                                cset = new HashSet<string>(StringComparer.Ordinal);
                                callersMap[targetKey] = cset;
                            }
                            cset.Add(callerKey);

                            if (IsDefaultUiSinkMember(dt, mr.Name, extraSinks))
                                methodUiSinks.Add(dt + "::" + mr.Name);
                            if (IsLogOrDebugSink(dt, mr.Name))
                                methodLogSinks.Add(dt + "::" + mr.Name);

                            string shortKey = dt + "::" + mr.Name;
                            bool isLocCall = locMethods.Contains(shortKey) || locMethods.Contains(mr.Name);
                            if (isLocCall)
                            {
                                string extractedKey = null;
                                bool isDynamic = false;
                                var dynamicParts = new List<string>();
                                if (mr.Parameters.Count == 1 && mr.Parameters[0].ParameterType.IsArray)
                                {
                                    int newarrIdx = -1;
                                    for (int b = i - 1; b >= Math.Max(0, i - 60); b--)
                                    {
                                        if (instrs[b].OpCode.Code == Code.Newarr) { newarrIdx = b; break; }
                                    }
                                    if (newarrIdx >= 0)
                                    {
                                        for (int k = newarrIdx + 1; k < i; k++)
                                        {
                                            if (GetConstInt(instrs[k]) == 0)
                                            {
                                                if (k + 1 < i && instrs[k + 1].OpCode.Code == Code.Ldstr &&
                                                    k + 2 < i && instrs[k + 2].OpCode.Code == Code.Stelem_Ref)
                                                {
                                                    extractedKey = instrs[k + 1].Operand as string;
                                                }
                                                else
                                                {
                                                    isDynamic = true;
                                                    for (int d = k + 1; d < i; d++)
                                                    {
                                                        if (instrs[d].OpCode.Code == Code.Stelem_Ref) break;
                                                        if (instrs[d].OpCode.Code == Code.Ldstr)
                                                            dynamicParts.Add(instrs[d].Operand as string);
                                                    }
                                                }
                                                break;
                                            }
                                        }
                                    }
                                    else isDynamic = true;
                                }
                                else
                                {
                                    var found = new List<string>();
                                    for (int b = Math.Max(0, i - 10); b < i; b++)
                                    {
                                        if (instrs[b].OpCode.Code == Code.Ldstr)
                                            found.Add(instrs[b].Operand as string);
                                    }
                                    if (found.Count == 1 && !string.IsNullOrEmpty(found[0]) && !found[0].EndsWith("_", StringComparison.Ordinal))
                                        extractedKey = found[0];
                                    else
                                    {
                                        isDynamic = true;
                                        dynamicParts.AddRange(found);
                                    }
                                }

                                locCallItems.Add(
                                    "{" +
                                    "\"type\":" + JsonStr(t.FullName) + "," +
                                    "\"method\":" + JsonStr(m.Name) + "," +
                                    "\"il_offset\":" + JsonStr(string.Format("IL_{0:x4}", ins.Offset)) + "," +
                                    "\"loc_method\":" + JsonStr(shortKey) + "," +
                                    "\"key\":" + JsonStr(extractedKey) + "," +
                                    "\"is_dynamic\":" + (isDynamic ? "true" : "false") + "," +
                                    "\"dynamic_parts\":[" + string.Join(",", dynamicParts.Select(JsonStr)) + "]" +
                                    "}"
                                );
                            }

                            if (IsDefaultUiSinkMember(dt, mr.Name, extraSinks) && dt != "System.String")
                            {
                                uiSinkItems.Add(
                                    "{" +
                                    "\"type\":" + JsonStr(t.FullName) + "," +
                                    "\"method\":" + JsonStr(m.Name) + "," +
                                    "\"il_offset\":" + JsonStr(string.Format("IL_{0:x4}", ins.Offset)) + "," +
                                    "\"sink\":" + JsonStr(shortKey) +
                                    "}"
                                );
                            }
                        }
                    }
                    else if (code == Code.Stfld || code == Code.Stsfld)
                    {
                        FieldReference fr = ins.Operand as FieldReference;
                        if (fr != null)
                        {
                            string dt = fr.DeclaringType != null ? fr.DeclaringType.FullName : "";
                            if (IsDefaultUiSinkMember(dt, fr.Name, extraSinks))
                                methodUiSinks.Add("STFLD:" + dt + "::" + fr.Name);
                        }
                    }
                }

                for (int i = 0; i < instrs.Count; i++)
                {
                    var ins = instrs[i];
                    if (ins.OpCode.Code != Code.Ldstr) continue;

                    hasLdstr = true;
                    totalLdstr++;
                    string val = ins.Operand as string ?? "";

                    var prevOps = new List<string>();
                    for (int b = Math.Max(0, i - 5); b < i; b++)
                        prevOps.Add(instrs[b].OpCode.Name + " " + FormatOperand(instrs[b].Operand));

                    var nextOps = new List<string>();
                    for (int f = i + 1; f < Math.Min(instrs.Count, i + 10); f++)
                        nextOps.Add(instrs[f].OpCode.Name + " " + FormatOperand(instrs[f].Operand));

                    var taintSinks = TraceTaintSinks(m, i);

                    ldstrItems.Add(
                        "{" +
                        "\"id\":" + totalLdstr + "," +
                        "\"type\":" + JsonStr(t.FullName) + "," +
                        "\"root_type\":" + JsonStr(rootType) + "," +
                        "\"base_type\":" + JsonStr(baseType) + "," +
                        "\"method\":" + JsonStr(m.Name) + "," +
                        "\"method_key\":" + JsonStr(mKey) + "," +
                        "\"signature\":" + JsonStr(mSig) + "," +
                        "\"return_type\":" + JsonStr(m.ReturnType.FullName) + "," +
                        "\"il_offset\":" + JsonStr(string.Format("IL_{0:x4}", ins.Offset)) + "," +
                        "\"value\":" + JsonStr(val) + "," +
                        "\"taint_sinks\":[" + string.Join(",", taintSinks.Select(JsonStr)) + "]," +
                        "\"method_ui_sinks\":[" + string.Join(",", methodUiSinks.Select(JsonStr)) + "]," +
                        "\"method_log_sinks\":[" + string.Join(",", methodLogSinks.Select(JsonStr)) + "]," +
                        "\"prev_ops\":[" + string.Join(",", prevOps.Select(JsonStr)) + "]," +
                        "\"next_ops\":[" + string.Join(",", nextOps.Select(JsonStr)) + "]" +
                        "}"
                    );
                }

                if (hasLdstr) methodsWithLdstr++;
            }
        }

        using (var sw = new StreamWriter(outJsonPath, false, new UTF8Encoding(false)))
        {
            sw.WriteLine("{");
            sw.WriteLine("  \"schema_version\": 1,");
            sw.WriteLine("  \"stats\": {");
            sw.WriteLine("    \"total_types\": " + allTypes.Count + ",");
            sw.WriteLine("    \"total_methods\": " + totalMethods + ",");
            sw.WriteLine("    \"methods_with_body\": " + methodsWithBody + ",");
            sw.WriteLine("    \"methods_with_ldstr\": " + methodsWithLdstr + ",");
            sw.WriteLine("    \"total_ldstr\": " + totalLdstr + ",");
            sw.WriteLine("    \"total_loc_calls\": " + locCallItems.Count + ",");
            sw.WriteLine("    \"total_ui_sink_calls\": " + uiSinkItems.Count);
            sw.WriteLine("  },");
            sw.WriteLine("  \"ldstr\": [");
            for (int i = 0; i < ldstrItems.Count; i++)
                sw.WriteLine("    " + ldstrItems[i] + (i + 1 < ldstrItems.Count ? "," : ""));
            sw.WriteLine("  ],");
            sw.WriteLine("  \"loc_calls\": [");
            for (int i = 0; i < locCallItems.Count; i++)
                sw.WriteLine("    " + locCallItems[i] + (i + 1 < locCallItems.Count ? "," : ""));
            sw.WriteLine("  ],");
            sw.WriteLine("  \"ui_sinks\": [");
            for (int i = 0; i < uiSinkItems.Count; i++)
                sw.WriteLine("    " + uiSinkItems[i] + (i + 1 < uiSinkItems.Count ? "," : ""));
            sw.WriteLine("  ],");
            sw.WriteLine("  \"callers\": {");
            var callerEntries = callersMap.OrderBy(kv => kv.Key, StringComparer.Ordinal).ToList();
            for (int i = 0; i < callerEntries.Count; i++)
            {
                var kv = callerEntries[i];
                sw.Write("    " + JsonStr(kv.Key) + ": [" + string.Join(",", kv.Value.OrderBy(x => x, StringComparer.Ordinal).Select(JsonStr)) + "]");
                sw.WriteLine(i + 1 < callerEntries.Count ? "," : "");
            }
            sw.WriteLine("  }");
            sw.WriteLine("}");
        }
    }
}
"""


# ---------------------------------------------------------------------------
# PowerShell + Mono.Cecil bridge
# ---------------------------------------------------------------------------

def _ps_single_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _version_sort_key(name: str) -> tuple[tuple[int, int | str], ...]:
    parts: list[tuple[int, int | str]] = []
    for tok in re.split(r"[.\-+]", name):
        if tok.isdigit():
            parts.append((1, int(tok)))
        else:
            parts.append((0, tok.lower()))
    return tuple(parts)


def _iter_nuget_mono_cecil_candidates() -> list[Path]:
    nuget_env = os.environ.get("NUGET_PACKAGES", "").strip()
    nuget_root = Path(nuget_env) if nuget_env else (Path.home() / ".nuget" / "packages")
    pkg_dir = nuget_root / "mono.cecil"
    if not pkg_dir.is_dir():
        return []
    preferred_tfms = ("net40", "net45", "net462", "netstandard2.0", "net35")
    out: list[Path] = []
    try:
        ver_dirs = sorted(
            (p for p in pkg_dir.iterdir() if p.is_dir()),
            key=lambda p: _version_sort_key(p.name),
            reverse=True,
        )
    except OSError:
        return []
    for vdir in ver_dirs:
        lib_dir = vdir / "lib"
        if not lib_dir.is_dir():
            continue
        seen_tfms: set[str] = set()
        for tfm in preferred_tfms:
            dll = lib_dir / tfm / "Mono.Cecil.dll"
            if dll.is_file():
                out.append(dll)
                seen_tfms.add(tfm)
        for dll in sorted(lib_dir.glob("*/Mono.Cecil.dll")):
            if dll.parent.name.lower() not in seen_tfms:
                out.append(dll)
    return out


def find_mono_cecil(cecil_arg: Path | None, dll_path: Path | None) -> Path:
    if cecil_arg is not None:
        if not cecil_arg.is_file():
            raise FileNotFoundError(f"找不到指定的 Mono.Cecil.dll: {cecil_arg}")
        return cecil_arg.resolve()
    env_cecil = os.environ.get("MONO_CECIL_DLL", "").strip()
    if env_cecil:
        p = Path(env_cecil)
        if not p.is_file():
            raise FileNotFoundError(f"环境变量 MONO_CECIL_DLL 指向的文件不存在: {p}")
        return p.resolve()

    candidates: list[Path] = []
    if dll_path is not None:
        # <GameDir>/<Game>_Data/Managed/Assembly-CSharp.dll -> <GameDir>/BepInEx/core/Mono.Cecil.dll
        managed = dll_path.resolve().parent
        for ancestor in (managed, managed.parent, managed.parent.parent, managed.parent.parent.parent):
            candidates.append(ancestor / "BepInEx" / "core" / "Mono.Cecil.dll")
            candidates.append(ancestor / "Mono.Cecil.dll")

    resolved_self = Path(__file__).resolve()
    candidates.append(resolved_self.parent / "Mono.Cecil.dll")
    local_tools_env = os.environ.get("LOCALIZATION_LOCAL_TOOLS_ROOT", "").strip()
    if local_tools_env:
        lt_root = Path(local_tools_env)
        candidates.append(lt_root / "Mono.Cecil.dll")
        candidates.append(lt_root / "mono.cecil" / "Mono.Cecil.dll")
    if len(resolved_self.parents) >= 2:
        tools_dir = resolved_self.parents[1]
        candidates.append(tools_dir / "local_tools" / "Mono.Cecil.dll")
        candidates.append(tools_dir / "local_tools" / "mono.cecil" / "Mono.Cecil.dll")
    candidates.extend(_iter_nuget_mono_cecil_candidates())

    for c in candidates:
        if c.is_file():
            return c.resolve()
    raise FileNotFoundError(
        "未能自动定位 Mono.Cecil.dll；请通过 `--cecil <path/to/Mono.Cecil.dll>`、环境变量 `MONO_CECIL_DLL`，"
        "或将 Mono.Cecil.dll 放入 `tools/local_tools/`（或目标游戏目录的 `BepInEx/core/`）。"
    )


def run_cecil_action(
    cecil_path: Path,
    action: str,
    *,
    dll_path: Path | None = None,
    dll_list: list[Path] | None = None,
    extra_sinks: list[str] | None = None,
    loc_methods: list[str] | None = None,
    disasm_pattern: str = "",
) -> str:
    ps_exe = shutil.which("powershell.exe")
    if ps_exe is None:
        raise RuntimeError(
            "未找到 Windows PowerShell (`powershell.exe`)，无法实时加载 Mono.Cecil.dll；"
            "非 Windows 环境请先在 Windows 导出后使用 `--from-raw` / `--metadata-json` 离线模式。"
        )
    tmp_dir = Path(tempfile.mkdtemp(prefix="shared_mono_il_"))
    try:
        cs_path = tmp_dir / "probe.cs"
        ps_path = tmp_dir / "run_probe.ps1"
        out_path = tmp_dir / ("out.txt" if action == "disasm" else "out.json")
        cs_path.write_text(CSHARP_MONO_PROBE, encoding="utf-8")

        lines = [
            "$ErrorActionPreference = 'Stop'",
            f"$cecil = {_ps_single_quote(str(cecil_path.resolve()))}",
            "[System.Reflection.Assembly]::LoadFrom($cecil) | Out-Null",
            f"$code = Get-Content -Raw -Encoding UTF8 {_ps_single_quote(str(cs_path))}",
            "Add-Type -TypeDefinition $code -ReferencedAssemblies @($cecil)",
        ]
        if action == "extract":
            assert dll_path is not None
            sinks_str = ",".join(extra_sinks or [])
            loc_str = ",".join(loc_methods or [])
            lines.append(
                f"[SharedMonoILProbe]::ExtractAll({_ps_single_quote(str(dll_path.resolve()))}, "
                f"{_ps_single_quote(sinks_str)}, {_ps_single_quote(loc_str)}, {_ps_single_quote(str(out_path))})"
            )
        elif action == "disasm":
            assert dll_path is not None
            lines.append(
                f"[SharedMonoILProbe]::Disasm({_ps_single_quote(str(dll_path.resolve()))}, "
                f"{_ps_single_quote(disasm_pattern)}, {_ps_single_quote(str(out_path))})"
            )
        elif action == "metadata":
            assert dll_list is not None
            list_file = tmp_dir / "dll_list.txt"
            list_file.write_text("\n".join(str(p.resolve()) for p in dll_list), encoding="utf-8")
            lines.append(
                f"[SharedMonoILProbe]::ExtractMetadata({_ps_single_quote(str(list_file))}, {_ps_single_quote(str(out_path))})"
            )
        else:
            raise ValueError(f"Unknown cecil action: {action}")

        ps_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        proc = subprocess.run(
            [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Mono.Cecil 探针执行失败 (exit {proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return out_path.read_text(encoding="utf-8")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Subcommand 1: `scan` -- full-assembly ldstr triage, accounting & cross-checks
# ---------------------------------------------------------------------------

RE_HAS_ALPHA = re.compile(r"[A-Za-z]")
RE_ENGLISH_PHRASE = re.compile(r"[A-Za-z]{2,}(?:[\s\-/:.,!?']+[A-Za-z0-9]+)+")
RE_RICHTEXT_ONLY = re.compile(r"^(?:</?[A-Za-z][^>]*>|\s)+$")
RE_SNAKE_OR_ID = re.compile(r"^[a-z][a-z0-9_]*_[a-z0-9_]+$")
RE_PATH_OR_URL = re.compile(r"^(?:https?://|file://|res://|[A-Za-z]:\\|[\w.-]+/[\w./-]+)")
RE_ASCII_SANITIZER = re.compile(r"\[\^[^\]]*(?:a-zA-Z|A-Za-z|a-z0-9|A-Z0-9)[^\]]*\]|\^\[(?:a-zA-Z|A-Za-z)[0-9\s._-]*\]")

UI_SINK_RE = re.compile(
    r"(?:set_text|SetText|set_tooltip|set_tooltipText|SetTooltip|SetLabel|SetTitle|SetHeader|"
    r"SetContent|SetSubtitle|SetDescription|PopupMenu::Show|TMP_Text|TMP_Dropdown|"
    r"UnityEngine\.UI\.Text|UnityEngine\.UI\.Dropdown|Tooltippable|"
    r"GUI::|GUILayout::|GUIContent|"
    r"^STFLD\s+.*::(?:header|title|subtitle|label|nameText|description|textField|tooltip|tooltipText|text)$)",
    re.IGNORECASE,
)
LOG_SINK_RE = re.compile(
    r"(?:UnityEngine\.Debug::|LogManager::|Logger::|Exception::\.ctor|::Log(?:Warning|Error|Exception|Format)?\()",
)

_LOC_HEADER_CELLS = frozenset({"id", "key", "keys", "string_id", "loc_key", "name", "tag", "token"})


def _matches_extra_ui_sink(sink_str: str, extra_sinks: set[str]) -> bool:
    if not extra_sinks:
        return False
    # sink_str looks like "CALL Type::Method(Args)" or "STFLD Type::Field"
    parts = sink_str.split(None, 1)
    if len(parts) < 2:
        return False
    body = parts[1].split("(", 1)[0]
    if body in extra_sinks:
        return True
    if "::" in body:
        dt, mn = body.split("::", 1)
        if dt in extra_sinks or mn in extra_sinks:
            return True
    return False


def load_loc_keys_file(path: Path) -> set[str]:
    """从 TSV / CSV / JSON 词表读取本地化键集合（小写归一化）。"""
    raw = path.read_text(encoding="utf-8-sig")
    keys: set[str] = set()
    if path.suffix.lower() == ".json":
        obj = json.loads(raw)
        if isinstance(obj, list):
            for item in obj:
                if isinstance(item, str) and item.strip():
                    keys.add(item.strip().lower())
                elif isinstance(item, dict):
                    for k in ("id", "key"):
                        if isinstance(item.get(k), str) and item[k].strip():
                            keys.add(item[k].strip().lower())
                            break
        elif isinstance(obj, dict):
            for k in obj.keys():
                if isinstance(k, str) and k.strip():
                    keys.add(k.strip().lower())
        return keys

    sep = "\t" if path.suffix.lower() == ".tsv" else ","
    reader = csv.reader(io.StringIO(raw), delimiter=sep)
    first_data_seen = False
    for row in reader:
        if not row:
            continue
        first = row[0].strip()
        if not first or first.startswith("//"):
            continue
        if not first_data_seen:
            first_data_seen = True
            if first.lower() in _LOC_HEADER_CELLS:
                continue
        keys.add(first.lower())
    return keys


def _is_debug_or_infra_type(root_type: str) -> bool:
    low = root_type.lower()
    return (
        low.startswith("debug")
        or low.endswith("logger")
        or "analytics" in low
        or low in ("logmanager", "consoleprodebug")
    )


def analyze_scan_data(
    raw: dict[str, Any],
    *,
    loc_keys: set[str] | None = None,
    scene_census: Any | None = None,
    baseline_manifest: dict[str, Any] | None = None,
    extra_ui_sinks: list[str] | None = None,
    min_score: int = 15,
) -> dict[str, Any]:
    """对提取出的全程序集 IL 数据做 100% 会计核平分类、UI 候选打分、场景覆写交叉检查与 ASCII 清洗正则巡检。"""
    ldstr_list: list[dict[str, Any]] = raw.get("ldstr") or []
    callers: dict[str, list[str]] = raw.get("callers") or {}
    loc_calls: list[dict[str, Any]] = raw.get("loc_calls") or []
    extra_sink_set = {s.strip() for s in (extra_ui_sinks or []) if s and s.strip()}

    buckets: dict[str, list[dict[str, Any]]] = {
        "ui_candidates": [],
        "log_or_debug": [],
        "loc_keys": [],
        "non_alpha_or_punct": [],
        "internal_other": [],
    }
    ascii_sanitizer_warnings: list[dict[str, Any]] = []

    for item in ldstr_list:
        val = str(item.get("value") or "")
        root_type = str(item.get("root_type") or item.get("type") or "")
        method = str(item.get("method") or "")
        taint_sinks: list[str] = list(item.get("taint_sinks") or [])
        method_ui_sinks: list[str] = list(item.get("method_ui_sinks") or [])

        # 检测可能剥离 CJK 玩家名/存档名的 ASCII 清洗正则
        if RE_ASCII_SANITIZER.search(val):
            ascii_sanitizer_warnings.append({
                "type": item.get("type"),
                "method": method,
                "il_offset": item.get("il_offset"),
                "value": val,
                "note": "疑似仅保留 ASCII 的正则字符集，若用于存档名/主角名/玩家输入清洗将导致 CJK 文本被清空或重名覆盖",
            })

        if not val or not RE_HAS_ALPHA.search(val) or RE_RICHTEXT_ONLY.match(val):
            buckets["non_alpha_or_punct"].append(item)
            continue

        all_log = bool(taint_sinks) and all(LOG_SINK_RE.search(s) for s in taint_sinks)
        if all_log or _is_debug_or_infra_type(root_type) or method in ("ToString", "ToStringVerbose"):
            buckets["log_or_debug"].append(item)
            continue

        if loc_keys is not None and val.lower() in loc_keys:
            buckets["loc_keys"].append(item)
            continue

        # UI 候选启发式打分（第 2 层软分流，绝不硬截断）
        score = 0
        reasons: list[str] = []
        direct_ui_sinks = [
            s for s in taint_sinks
            if UI_SINK_RE.search(s) or _matches_extra_ui_sink(s, extra_sink_set)
        ]
        if direct_ui_sinks:
            score += 45
            reasons.append("direct_ui_sink")
        elif method_ui_sinks:
            score += 20
            reasons.append("method_has_ui_sink")

        ret_tainted = any(s.startswith("RET System.String") for s in taint_sinks)
        if ret_tainted:
            m_callers = callers.get(item.get("method_key") or "", [])
            if m_callers:
                score += 15
                reasons.append("returns_string_to_callers")

        if RE_ENGLISH_PHRASE.search(val) and not RE_PATH_OR_URL.match(val) and not RE_ASCII_SANITIZER.search(val):
            score += 15
            reasons.append("english_phrase")
        elif val.isupper() and len(val) >= 3 and not RE_SNAKE_OR_ID.match(val):
            score += 10
            reasons.append("all_caps_label")

        if RE_SNAKE_OR_ID.match(val) or RE_PATH_OR_URL.match(val):
            score -= 25
            reasons.append("id_or_path_penalty")

        if score >= min_score:
            enriched = dict(item)
            enriched["candidate_score"] = score
            enriched["candidate_reasons"] = reasons
            enriched["direct_ui_sinks"] = direct_ui_sinks
            enriched["callers"] = callers.get(item.get("method_key") or "", [])[:12]
            buckets["ui_candidates"].append(enriched)
        else:
            buckets["internal_other"].append(item)

    buckets["ui_candidates"].sort(
        key=lambda x: (-x["candidate_score"], str(x.get("type")), str(x.get("method")), str(x.get("il_offset")))
    )

    # 本地化调用键缺口核验
    loc_audit: dict[str, Any] | None = None
    if loc_calls:
        missing_keys: list[dict[str, Any]] = []
        matched_literal: set[str] = set()
        dynamic_count = 0
        for lc in loc_calls:
            if lc.get("is_dynamic") or not lc.get("key"):
                dynamic_count += 1
                continue
            k = str(lc["key"])
            if loc_keys is not None:
                if k.lower() in loc_keys:
                    matched_literal.add(k)
                else:
                    missing_keys.append(lc)
            else:
                matched_literal.add(k)
        loc_audit = {
            "total_calls": len(loc_calls),
            "unique_matched_literal_keys": len(matched_literal),
            "dynamic_calls_count": dynamic_count,
            "missing_literal_keys_count": len(missing_keys),
            "missing_literal_keys": missing_keys[:100],
        }

    # 场景静态文本 vs C# 运行时 UI 汇点覆写交叉检查（仅保留经污点追踪直达 UI 汇点的高置信项，降噪防误报）
    scene_overlaps: list[dict[str, Any]] = []
    if scene_census is not None:
        if isinstance(scene_census, dict):
            records = (
                scene_census.get("records")
                or scene_census.get("items")
                or scene_census.get("entries")
            )
        else:
            records = scene_census
        if isinstance(records, list):
            ui_by_norm: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for cand in buckets["ui_candidates"]:
                if not cand.get("direct_ui_sinks"):
                    continue
                norm = re.sub(r"^[\(\[\s]+|[\)\]\s]+$", "", str(cand.get("value") or "")).strip().lower()
                if len(norm) >= 2:
                    ui_by_norm[norm].append(cand)
            seen_pairs: set[tuple[str, str, str]] = set()
            for rec in records:
                if not isinstance(rec, dict):
                    continue
                stext = str(rec.get("text") or rec.get("original") or rec.get("source") or "").strip()
                norm = re.sub(r"^[\(\[\s]+|[\)\]\s]+$", "", stext).strip().lower()
                if norm in ui_by_norm:
                    for hit in ui_by_norm[norm]:
                        pair_key = (norm, str(hit.get("type")), str(hit.get("method")))
                        if pair_key in seen_pairs:
                            continue
                        seen_pairs.add(pair_key)
                        scene_overlaps.append({
                            "scene_text": stext,
                            "game_object": rec.get("game_object"),
                            "csharp_type": hit.get("type"),
                            "csharp_method": hit.get("method"),
                            "il_offset": hit.get("il_offset"),
                            "csharp_value": hit.get("value"),
                            "direct_ui_sinks": hit.get("direct_ui_sinks"),
                            "note": "场景静态文本与 C# 运行时 UI 写入串重叠，仅补场景静态键可能被运行时覆写",
                        })

    # 基线清单漂移检测（支持未来游戏版本更新发现新增 UI 硬编码）
    drift_new_ui_candidates: list[dict[str, Any]] = []
    if baseline_manifest is not None:
        known_triples: set[tuple[str, str, str]] = set()
        for entry in baseline_manifest.get("known_ldstr", []):
            if isinstance(entry, dict):
                known_triples.add((
                    str(entry.get("type") or ""),
                    str(entry.get("method") or ""),
                    str(entry.get("value") or ""),
                ))
        for cand in buckets["ui_candidates"]:
            triple = (str(cand.get("type") or ""), str(cand.get("method") or ""), str(cand.get("value") or ""))
            if triple not in known_triples:
                drift_new_ui_candidates.append(cand)

    accounting_sum = sum(len(v) for v in buckets.values())
    total_ldstr = len(ldstr_list)

    return {
        "schema_version": 1,
        "summary": {
            "total_types": (raw.get("stats") or {}).get("total_types", 0),
            "total_methods": (raw.get("stats") or {}).get("total_methods", 0),
            "total_ldstr": total_ldstr,
            "accounting_sum": accounting_sum,
            "accounting_ok": accounting_sum == total_ldstr,
            "ui_candidates_count": len(buckets["ui_candidates"]),
            "log_or_debug_count": len(buckets["log_or_debug"]),
            "loc_keys_count": len(buckets["loc_keys"]),
            "non_alpha_or_punct_count": len(buckets["non_alpha_or_punct"]),
            "internal_other_count": len(buckets["internal_other"]),
            "scene_runtime_overlap_count": len(scene_overlaps),
            "ascii_sanitizer_warning_count": len(ascii_sanitizer_warnings),
            "drift_new_ui_candidates_count": len(drift_new_ui_candidates),
        },
        "ui_candidates": buckets["ui_candidates"],
        "scene_runtime_overlaps": scene_overlaps,
        "ascii_sanitizer_warnings": ascii_sanitizer_warnings,
        "loc_audit": loc_audit,
        "drift_new_ui_candidates": drift_new_ui_candidates,
    }


# ---------------------------------------------------------------------------
# Subcommand 2: `verify-plugin` -- Tier 1 deterministic Harmony & reflection gate
# ---------------------------------------------------------------------------

def _advance_cs_literal(src: str, i: int) -> int:
    """若 `src[i]` 为 C# 字符串或字符字面量起始（含 @"..."/$@"..."/@$"..."/"..."/$"..."/'...'），返回字面量后的偏移；否则返回 i。"""
    n = len(src)
    if i >= n:
        return i
    ch = src[i]
    # Verbatim string: @"...", $@"...", @$"..."
    verb_start = -1
    if ch == "@" and i + 1 < n and src[i + 1] == '"':
        verb_start = i + 2
    elif ch == "$" and i + 2 < n and src[i + 1] == "@" and src[i + 2] == '"':
        verb_start = i + 3
    elif ch == "@" and i + 2 < n and src[i + 1] == "$" and src[i + 2] == '"':
        verb_start = i + 3
    if verb_start >= 0:
        j = verb_start
        while j < n:
            if src[j] == '"':
                if j + 1 < n and src[j + 1] == '"':
                    j += 2
                    continue
                return j + 1
            j += 1
        return n

    # Interpolated or regular string: $"..." or "..."
    str_start = -1
    if ch == "$" and i + 1 < n and src[i + 1] == '"':
        str_start = i + 2
    elif ch == '"':
        str_start = i + 1
    if str_start >= 0:
        j = str_start
        while j < n:
            if src[j] == "\\" and j + 1 < n:
                j += 2
                continue
            if src[j] == '"':
                return j + 1
            j += 1
        return n

    # Char literal: 'a', '\'', '"', '{', '}'
    if ch == "'":
        j = i + 1
        while j < n:
            if src[j] == "\\" and j + 1 < n:
                j += 2
                continue
            if src[j] == "'":
                return j + 1
            if src[j] == "\n":
                return i + 1
            j += 1
        return n

    return i


def _strip_cs_comments_preserving_lines(src: str) -> str:
    """移除 C# // 与 /* */ 注释但保留换行符（使行号精确不变），同时不误伤字符串/字符字面量内的 //。"""
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        nxt = _advance_cs_literal(src, i)
        if nxt > i:
            out.append(src[i:nxt])
            i = nxt
            continue
        ch = src[i]
        # Single-line comment
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            i += 2
            while i < n and src[i] != "\n":
                i += 1
            continue
        # Multi-line comment
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                if src[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_top_level_args(arg_str: str) -> list[str]:
    args: list[str] = []
    cur: list[str] = []
    depth = 0
    angle_depth = 0
    i = 0
    n = len(arg_str)
    while i < n:
        nxt = _advance_cs_literal(arg_str, i)
        if nxt > i:
            cur.append(arg_str[i:nxt])
            i = nxt
            continue
        ch = arg_str[i]
        if ch in "([{":
            depth += 1
            cur.append(ch)
        elif ch in ")]}":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif ch == "<":
            angle_depth += 1
            cur.append(ch)
        elif ch == ">":
            angle_depth = max(0, angle_depth - 1)
            cur.append(ch)
        elif ch == "," and depth == 0 and angle_depth == 0:
            args.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        args.append(tail)
    return args


def _find_balanced_call_end(src: str, open_paren_idx: int) -> int:
    depth = 0
    i = open_paren_idx
    n = len(src)
    while i < n:
        nxt = _advance_cs_literal(src, i)
        if nxt > i:
            i = nxt
            continue
        ch = src[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _find_balanced_brace_end(src: str, open_brace_idx: int) -> int:
    depth = 0
    i = open_brace_idx
    n = len(src)
    while i < n:
        nxt = _advance_cs_literal(src, i)
        if nxt > i:
            i = nxt
            continue
        ch = src[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _find_balanced_bracket_end(src: str, open_bracket_idx: int) -> int:
    depth = 0
    i = open_bracket_idx
    n = len(src)
    while i < n:
        nxt = _advance_cs_literal(src, i)
        if nxt > i:
            i = nxt
            continue
        ch = src[i]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


_CS_BUILTIN_TYPE_MAP = {
    "bool": "System.Boolean",
    "byte": "System.Byte",
    "sbyte": "System.SByte",
    "char": "System.Char",
    "decimal": "System.Decimal",
    "double": "System.Double",
    "float": "System.Single",
    "int": "System.Int32",
    "uint": "System.UInt32",
    "long": "System.Int64",
    "ulong": "System.UInt64",
    "object": "System.Object",
    "short": "System.Int16",
    "ushort": "System.UInt16",
    "string": "System.String",
    "void": "System.Void",
}

_CS_GENERIC_SHORT_MAP = {
    "List": "System.Collections.Generic.List",
    "Dictionary": "System.Collections.Generic.Dictionary",
    "HashSet": "System.Collections.Generic.HashSet",
    "Queue": "System.Collections.Generic.Queue",
    "Stack": "System.Collections.Generic.Stack",
    "IEnumerable": "System.Collections.Generic.IEnumerable",
    "IList": "System.Collections.Generic.IList",
    "IDictionary": "System.Collections.Generic.IDictionary",
    "ICollection": "System.Collections.Generic.ICollection",
    "Action": "System.Action",
    "Func": "System.Func",
    "Nullable": "System.Nullable",
}

_POLYMORPHIC_DYNAMIC_BASES = frozenset({
    "System.Object",
    "UnityEngine.Object",
    "UnityEngine.Component",
    "UnityEngine.Behaviour",
    "UnityEngine.MonoBehaviour",
    "UnityEngine.ScriptableObject",
    "UnityEngine.Transform",
    "UnityEngine.RectTransform",
    "UnityEngine.UI.Selectable",
    "UnityEngine.UI.Graphic",
})


def _normalize_cs_type_name(inner: str) -> str:
    s = inner.strip()
    if not s:
        return s
    if s.endswith("[]"):
        return _normalize_cs_type_name(s[:-2]) + "[]"
    if s.endswith("?"):
        base = _normalize_cs_type_name(s[:-1])
        return f"System.Nullable`1<{base}>"
    if "<" in s and s.endswith(">"):
        b, args_s = s.split("<", 1)
        b_clean = b.strip()
        args = _split_top_level_args(args_s[:-1])
        norm_args = [_normalize_cs_type_name(a) for a in args]
        mapped_b = _CS_GENERIC_SHORT_MAP.get(b_clean, b_clean)
        return f"{mapped_b}`{len(norm_args)}<{','.join(norm_args)}>"
    return _CS_BUILTIN_TYPE_MAP.get(s, s)


def _normalize_cs_type_token(tok: str, var_types: dict[str, str]) -> str | None:
    t = tok.strip()
    if not t:
        return None
    m_byref = re.fullmatch(r"(.+?)\s*\.MakeByRefType\s*\(\s*\)", t, re.DOTALL)
    if m_byref:
        inner_norm = _normalize_cs_type_token(m_byref.group(1), var_types)
        return (inner_norm + "&") if inner_norm else None
    m_arr = re.fullmatch(r"(.+?)\s*\.MakeArrayType\s*\(\s*\)", t, re.DOTALL)
    if m_arr:
        inner_norm = _normalize_cs_type_token(m_arr.group(1), var_types)
        return (inner_norm + "[]") if inner_norm else None
    m_generic = re.fullmatch(
        r"typeof\s*\(\s*([A-Za-z_][\w.]*)\s*<(\s*,*\s*)>\s*\)\s*\.MakeGenericType\s*\((.*)\)",
        t,
        re.DOTALL,
    )
    if m_generic:
        base_raw = m_generic.group(1).strip()
        commas = m_generic.group(2)
        arity = commas.count(",") + 1
        mapped_base = _CS_GENERIC_SHORT_MAP.get(base_raw, base_raw)
        raw_args = _split_top_level_args(m_generic.group(3))
        norm_args: list[str] = []
        for a in raw_args:
            na = _normalize_cs_type_token(a, var_types)
            norm_args.append(na if na is not None else "?")
        if norm_args and len(norm_args) == arity and all(x != "?" for x in norm_args):
            return f"{mapped_base}`{arity}<{','.join(norm_args)}>"
        return f"{mapped_base}`{arity}"
    m_typeof = re.fullmatch(r"typeof\s*\(\s*([^)]+?)\s*\)", t)
    if m_typeof:
        return _normalize_cs_type_name(m_typeof.group(1))
    if t in var_types:
        return var_types[t]
    return None


def _parse_param_types_expr(expr: str, var_types: dict[str, str]) -> list[str] | None:
    """解析 `null` / `Type.EmptyTypes` / `new[] { typeof(bool), ... }` -> None(未指定) 或 参数类型列表。"""
    s = expr.strip()
    if not s or s == "null":
        return None
    if "ArgumentType." in s:
        return None
    if s in ("Type.EmptyTypes", "System.Type.EmptyTypes", "new Type[0]", "new System.Type[0]"):
        return []
    m = re.search(r"new(?:\s+(?:System\.)?Type)?\s*\[\s*\]\s*\{(.*)\}", s, re.DOTALL)
    if not m:
        return None
    inner = m.group(1).strip()
    if not inner:
        return []
    items = _split_top_level_args(inner)
    parsed: list[str] = []
    for it in items:
        norm = _normalize_cs_type_token(it, var_types)
        parsed.append(norm if norm is not None else "?")
    return parsed


def _parse_string_literal(expr: str) -> str | None:
    s = expr.strip()
    if len(s) >= 3 and s.startswith('@"') and s.endswith('"'):
        return s[2:-1].replace('""', '"')
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    return None


def _parse_nameof(expr: str) -> str | None:
    s = expr.strip()
    m = re.fullmatch(r"nameof\s*\(\s*([A-Za-z_][\w.]*)\s*\)", s)
    if m:
        return m.group(1).rsplit(".", 1)[-1]
    return _parse_string_literal(s)


def _compute_literal_spans(src: str) -> tuple[list[int], list[int]]:
    """一次线性扫描收集所有字符串与字符字面量区间 `(starts, ends)`，供 `bisect` 排除字面量内假代码匹配。"""
    starts: list[int] = []
    ends: list[int] = []
    i = 0
    n = len(src)
    while i < n:
        nxt = _advance_cs_literal(src, i)
        if nxt > i:
            starts.append(i)
            ends.append(nxt)
            i = nxt
        else:
            i += 1
    return starts, ends


def _in_literal_spans(pos: int, spans: tuple[list[int], list[int]]) -> bool:
    starts, ends = spans
    idx = bisect.bisect_right(starts, pos) - 1
    return idx >= 0 and pos < ends[idx]


def _extract_cs_usings(clean_src: str) -> list[str]:
    usings: list[str] = []
    for m in re.finditer(r"^\s*using\s+(?:static\s+)?([A-Za-z_][\w.]*)\s*;", clean_src, re.MULTILINE):
        ns = m.group(1)
        if ns not in usings:
            usings.append(ns)
    return usings


class MetadataIndex:
    """封装从 Mono.Cecil 导出的多程序集类型元数据，提供精确类型/继承链/子类成员解析。"""

    def __init__(self, meta: dict[str, Any]) -> None:
        self.assemblies: list[str] = list(meta.get("assemblies") or [])
        self.has_bcl: bool = any(
            a.lower() in ("mscorlib.dll", "system.private.corelib.dll", "netstandard.dll")
            for a in self.assemblies
        )
        self.by_full: dict[str, dict[str, Any]] = {}
        self.by_short: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for t in meta.get("types") or []:
            full = str(t.get("full_name") or "")
            if not full:
                continue
            self.by_full[full] = t
            short = str(t.get("name") or full.rsplit(".", 1)[-1].rsplit("/", 1)[-1])
            self.by_short[short].append(t)

        # 建立基类 -> 直接子类索引，用于判断 obj.GetType() 动态子类型成员可达性
        self.subtypes_by_full: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for t in self.by_full.values():
            base_name = str(t.get("base_type") or "")
            if not base_name:
                continue
            base_t = self.resolve_type(base_name)
            if base_t is not None and base_t.get("full_name") != t.get("full_name"):
                self.subtypes_by_full[str(base_t["full_name"])].append(t)

    def _lookup_full_or_nested(self, name: str) -> dict[str, Any] | None:
        if name in self.by_full:
            return self.by_full[name]
        if "." in name:
            parts = name.split(".")
            for cut in range(len(parts) - 1, 0, -1):
                cand = ".".join(parts[:cut]) + "/" + "/".join(parts[cut:])
                if cand in self.by_full:
                    return self.by_full[cand]
        if "<" in name:
            base = name.split("<", 1)[0]
            if base in self.by_full:
                return self.by_full[base]
        return None

    def resolve_type(self, name: str | None, *, usings: list[str] | None = None) -> dict[str, Any] | None:
        if not name:
            return None
        clean = name.strip().rstrip("&")
        if clean in _CS_BUILTIN_TYPE_MAP:
            clean = _CS_BUILTIN_TYPE_MAP[clean]
        hit = self._lookup_full_or_nested(clean)
        if hit is not None:
            return hit

        # 按 C# using 命名空间顺序尝试限定名与嵌套类（如 using MyNs; + Outer.Inner -> MyNs.Outer/Inner）
        if usings:
            for ns in usings:
                cand_hit = self._lookup_full_or_nested(f"{ns}.{clean}")
                if cand_hit is not None:
                    return cand_hit

        # 尝试解析短外层类嵌套路径（如 Outer.Inner -> Ns.Outer/Inner）
        if "." in clean:
            parts = clean.split(".")
            outer = self.resolve_type(parts[0], usings=usings)
            if outer is not None:
                nested_full = f"{outer['full_name']}/{'/'.join(parts[1:])}"
                if nested_full in self.by_full:
                    return self.by_full[nested_full]

        hits = self.by_short.get(clean, [])
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            game_hits = [h for h in hits if h.get("assembly") == "Assembly-CSharp.dll"]
            if len(game_hits) == 1:
                return game_hits[0]
            global_hits = [h for h in hits if not h.get("namespace")]
            if len(global_hits) == 1:
                return global_hits[0]
        return None

    def is_external_unloaded_bcl(self, type_name: str) -> bool:
        if self.has_bcl:
            return False
        s = type_name.strip()
        return s.startswith(("System.", "Mono.", "Microsoft."))

    def _walk_hierarchy(self, tinfo: dict[str, Any]) -> list[dict[str, Any]]:
        chain: list[dict[str, Any]] = []
        seen: set[str] = set()
        cur: dict[str, Any] | None = tinfo
        while cur is not None:
            fn = str(cur.get("full_name") or "")
            if not fn or fn in seen:
                break
            seen.add(fn)
            chain.append(cur)
            base_name = str(cur.get("base_type") or "")
            if not base_name:
                break
            cur = self.resolve_type(base_name)
        return chain

    def _walk_subtypes(self, tinfo: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        root_fn = str(tinfo.get("full_name") or "")
        seen: set[str] = {root_fn}
        queue = list(self.subtypes_by_full.get(root_fn, []))
        while queue:
            cur = queue.pop(0)
            fn = str(cur.get("full_name") or "")
            if not fn or fn in seen:
                continue
            seen.add(fn)
            out.append(cur)
            queue.extend(self.subtypes_by_full.get(fn, []))
        return out

    def find_field(
        self,
        tinfo: dict[str, Any],
        field_name: str,
        *,
        declared_only: bool = False,
        include_subtypes: bool = False,
    ) -> dict[str, Any] | None:
        search_list = [tinfo] if declared_only else self._walk_hierarchy(tinfo)
        for cur in search_list:
            for f in cur.get("fields") or []:
                if f.get("name") == field_name:
                    return f
        if include_subtypes and not declared_only:
            for sub in self._walk_subtypes(tinfo):
                for f in sub.get("fields") or []:
                    if f.get("name") == field_name:
                        return f
        return None

    def find_property(
        self,
        tinfo: dict[str, Any],
        prop_name: str,
        *,
        declared_only: bool = False,
        include_subtypes: bool = False,
    ) -> dict[str, Any] | None:
        search_list = [tinfo] if declared_only else self._walk_hierarchy(tinfo)
        for cur in search_list:
            for p in cur.get("properties") or []:
                if p.get("name") == prop_name:
                    return p
        if include_subtypes and not declared_only:
            for sub in self._walk_subtypes(tinfo):
                for p in sub.get("properties") or []:
                    if p.get("name") == prop_name:
                        return p
        return None

    def find_methods(
        self,
        tinfo: dict[str, Any],
        method_name: str,
        *,
        declared_only: bool = False,
        include_subtypes: bool = False,
    ) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        seen_sigs: set[tuple[str, int, tuple[str, ...]]] = set()
        search_list = [tinfo] if declared_only else self._walk_hierarchy(tinfo)
        for cur in search_list:
            for m in cur.get("methods") or []:
                if m.get("name") == method_name:
                    sig = (
                        str(m.get("name")),
                        int(m.get("generic_arity") or 0),
                        tuple(str(p.get("type") or "") for p in (m.get("params") or [])),
                    )
                    if sig not in seen_sigs:
                        seen_sigs.add(sig)
                        found.append(m)
        if not found and include_subtypes and not declared_only:
            for sub in self._walk_subtypes(tinfo):
                for m in sub.get("methods") or []:
                    if m.get("name") == method_name:
                        sig = (
                            str(m.get("name")),
                            int(m.get("generic_arity") or 0),
                            tuple(str(p.get("type") or "") for p in (m.get("params") or [])),
                        )
                        if sig not in seen_sigs:
                            seen_sigs.add(sig)
                            found.append(m)
        return found

    def type_matches(
        self,
        expected_tok: str,
        actual_full: str,
        *,
        usings: list[str] | None = None,
        generic_params: set[str] | None = None,
    ) -> bool:
        if expected_tok == "?":
            return True
        if expected_tok == actual_full:
            return True
        exp_norm = _normalize_cs_type_name(expected_tok.strip().rstrip("&"))
        actual_no_ref = actual_full.strip().rstrip("&")
        if exp_norm == actual_no_ref:
            return True

        # 泛型方法/类型形参（如 T / TKey）可匹配任意具体实参类型
        if generic_params and actual_no_ref in generic_params:
            return True

        # 数组后缀统一剥离再递归比对（修复 List<string>[] 与 T[] 误报）
        if exp_norm.endswith("[]") or actual_no_ref.endswith("[]"):
            if exp_norm.endswith("[]") and actual_no_ref.endswith("[]"):
                return self.type_matches(
                    exp_norm[:-2],
                    actual_no_ref[:-2],
                    usings=usings,
                    generic_params=generic_params,
                )
            return False

        # 泛型统一拆解：兼容 C# `List<object>` / `Dictionary<string, int>` 与 CLR `System.Collections.Generic.List`1<System.Object>`
        if "<" in exp_norm and exp_norm.endswith(">") and "<" in actual_no_ref and actual_no_ref.endswith(">"):
            exp_base, exp_args_s = exp_norm.split("<", 1)
            act_base, act_args_s = actual_no_ref.split("<", 1)
            exp_args = _split_top_level_args(exp_args_s[:-1])
            act_args = _split_top_level_args(act_args_s[:-1])
            exp_base_clean = re.sub(r"`\d+$", "", exp_base.strip()).rsplit(".", 1)[-1].rsplit("/", 1)[-1]
            act_base_clean = re.sub(r"`\d+$", "", act_base.strip()).rsplit(".", 1)[-1].rsplit("/", 1)[-1]
            if exp_base_clean == act_base_clean and len(exp_args) == len(act_args):
                return all(
                    self.type_matches(ea, aa, usings=usings, generic_params=generic_params)
                    for ea, aa in zip(exp_args, act_args)
                )
            return False

        # 无泛型实参时允许匹配开放泛型短名（如 List`1 / Dictionary`2）
        if "`" in exp_norm and "<" not in exp_norm and "`" in actual_no_ref:
            exp_base_clean = exp_norm.split("<", 1)[0].rsplit(".", 1)[-1]
            act_base_clean = actual_no_ref.split("<", 1)[0].rsplit(".", 1)[-1]
            if exp_base_clean == act_base_clean:
                return True

        if actual_no_ref.rsplit(".", 1)[-1].rsplit("/", 1)[-1] == exp_norm.rsplit(".", 1)[-1].rsplit("/", 1)[-1]:
            return True
        exp_t = self.resolve_type(exp_norm, usings=usings)
        act_t = self.resolve_type(actual_no_ref, usings=usings)
        if exp_t is not None and act_t is not None and exp_t.get("full_name") == act_t.get("full_name"):
            return True
        return False


_CS_NON_METHOD_KEYWORDS = frozenset({
    "if", "for", "foreach", "while", "switch", "catch", "using", "lock", "fixed",
    "else", "do", "try", "finally", "return", "throw", "new", "yield", "await",
    "get", "set", "add", "remove", "where", "nameof", "typeof", "sizeof", "default",
})
_CS_NON_RETTYPE_KEYWORDS = frozenset({
    "new", "return", "throw", "yield", "await", "else", "case", "goto", "in",
    "out", "ref", "is", "as", "typeof", "nameof", "sizeof", "default", "delegate",
    "class", "struct", "interface", "enum", "namespace", "using",
})


def _extract_cs_classes(clean_src: str, lit_spans: tuple[list[int], list[int]] | None = None) -> list[dict[str, Any]]:
    """提取 C# 源码中的 class / struct 声明区间，供属性归属与构造函数识别使用。"""
    if lit_spans is None:
        lit_spans = _compute_literal_spans(clean_src)
    classes: list[dict[str, Any]] = []
    pat = re.compile(
        r"(?:^|[\{\};\]\n])\s*(?:(?:public|private|protected|internal|static|abstract|sealed|partial|unsafe|new)\s+)*"
        r"(?:class|struct)\s+([A-Za-z_]\w*)(?:\s*<[^>]+>)?[^{;]*\{"
    )
    for m in pat.finditer(clean_src):
        brace_open = m.end() - 1
        if _in_literal_spans(brace_open, lit_spans):
            continue
        brace_close = _find_balanced_brace_end(clean_src, brace_open)
        if brace_close < 0:
            continue
        decl_start = m.start()
        if clean_src[decl_start] in "{};]\n":
            decl_start += 1
        while decl_start < brace_open and clean_src[decl_start].isspace():
            decl_start += 1
        if _in_literal_spans(decl_start, lit_spans):
            continue
        classes.append({
            "name": m.group(1),
            "start": decl_start,
            "body_start": brace_open + 1,
            "body_end": brace_close,
            "line": clean_src.count("\n", 0, decl_start) + 1,
        })
    return classes


def _parse_cs_params(params_raw: str) -> list[tuple[str, str]]:
    params: list[tuple[str, str]] = []
    if not params_raw.strip():
        return params
    for p in _split_top_level_args(params_raw):
        p_clean = re.sub(r"\[[^\]]*\]", "", p).strip()
        p_clean = re.sub(r"\b(?:ref|out|in|params|this)\b", "", p_clean).strip()
        p_clean = p_clean.split("=", 1)[0].strip()
        parts = p_clean.rsplit(None, 1)
        if len(parts) == 2:
            params.append((parts[0].strip(), parts[1].strip()))
    return params


def _extract_cs_methods(
    clean_src: str,
    classes: list[dict[str, Any]] | None = None,
    lit_spans: tuple[list[int], list[int]] | None = None,
) -> list[dict[str, Any]]:
    """提取 C# 源码中的方法与构造函数定义（含默认 private 方法、倒序修饰符、泛型方法与构造函数）。"""
    if lit_spans is None:
        lit_spans = _compute_literal_spans(clean_src)
    if classes is None:
        classes = _extract_cs_classes(clean_src, lit_spans)

    def enclosing_class_of(pos: int) -> dict[str, Any] | None:
        best = None
        for c in classes:
            if c["body_start"] <= pos <= c["body_end"]:
                if best is None or (c["body_end"] - c["body_start"]) < (best["body_end"] - best["body_start"]):
                    best = c
        return best

    methods: list[dict[str, Any]] = []
    seen_braces: set[int] = set()

    # 1. 常规方法（支持可选访问修饰符、任意修饰符顺序与泛型 <T>）
    method_pat = re.compile(
        r"(?:^|[\{\};\]\n])[ \t]*"
        r"(?:(?:public|private|protected|internal|static|virtual|override|abstract|sealed|async|new|unsafe|extern|partial)\s+)*"
        r"([A-Za-z_][\w.<>,\[\]\s?]*?)\s+([A-Za-z_]\w*)(?:\s*<[^>]+>)?\s*\("
    )
    for m in method_pat.finditer(clean_src):
        ret_type = m.group(1).strip()
        name = m.group(2)
        if name in _CS_NON_METHOD_KEYWORDS:
            continue
        first_ret_tok = re.split(r"[\s.<\[\?]", ret_type, maxsplit=1)[0]
        if first_ret_tok in _CS_NON_RETTYPE_KEYWORDS:
            continue
        paren_open = m.end() - 1
        if _in_literal_spans(paren_open, lit_spans):
            continue
        paren_close = _find_balanced_call_end(clean_src, paren_open)
        if paren_close < 0:
            continue
        after = clean_src[paren_close + 1:]
        m_brace = re.match(r"\s*(?:where\b[^{;]*?)?\{", after, re.DOTALL)
        if not m_brace:
            continue
        brace_open = paren_close + 1 + m_brace.end() - 1
        if brace_open in seen_braces or _in_literal_spans(brace_open, lit_spans):
            continue
        brace_close = _find_balanced_brace_end(clean_src, brace_open)
        if brace_close < 0:
            continue
        seen_braces.add(brace_open)

        decl_start = m.start()
        if clean_src[decl_start] in "{};]\n":
            decl_start += 1
        while decl_start < paren_open and clean_src[decl_start].isspace():
            decl_start += 1
        if _in_literal_spans(decl_start, lit_spans):
            continue
        enc_cls = enclosing_class_of(decl_start)
        methods.append({
            "name": name,
            "params": _parse_cs_params(clean_src[paren_open + 1:paren_close]),
            "start": decl_start,
            "body_start": brace_open + 1,
            "body_end": brace_close,
            "line": clean_src.count("\n", 0, decl_start) + 1,
            "class_body_start": enc_cls["body_start"] if enc_cls else -1,
            "class_name": enc_cls["name"] if enc_cls else "",
        })

    # 2. 构造函数（public/private/protected/internal/static ClassName(...) [: base/this(...)] {）
    ctor_pat = re.compile(
        r"(?:^|[\{\};\]\n])[ \t]*"
        r"(?:(?:public|private|protected|internal|static)\s+)+"
        r"([A-Za-z_]\w*)\s*\("
    )
    for m in ctor_pat.finditer(clean_src):
        name = m.group(1)
        if name in _CS_NON_METHOD_KEYWORDS:
            continue
        decl_start = m.start()
        if clean_src[decl_start] in "{};]\n":
            decl_start += 1
        while decl_start < m.end() and clean_src[decl_start].isspace():
            decl_start += 1
        if _in_literal_spans(decl_start, lit_spans):
            continue
        enc_cls = enclosing_class_of(decl_start)
        if enc_cls is None or enc_cls["name"] != name:
            continue
        paren_open = m.end() - 1
        if _in_literal_spans(paren_open, lit_spans):
            continue
        paren_close = _find_balanced_call_end(clean_src, paren_open)
        if paren_close < 0:
            continue
        after = clean_src[paren_close + 1:]
        m_brace = re.match(r"\s*(?::\s*(?:base|this)\s*\([^)]*\))?\s*\{", after, re.DOTALL)
        if not m_brace:
            continue
        brace_open = paren_close + 1 + m_brace.end() - 1
        if brace_open in seen_braces or _in_literal_spans(brace_open, lit_spans):
            continue
        brace_close = _find_balanced_brace_end(clean_src, brace_open)
        if brace_close < 0:
            continue
        seen_braces.add(brace_open)
        methods.append({
            "name": name,
            "params": _parse_cs_params(clean_src[paren_open + 1:paren_close]),
            "start": decl_start,
            "body_start": brace_open + 1,
            "body_end": brace_close,
            "line": clean_src.count("\n", 0, decl_start) + 1,
            "class_body_start": enc_cls["body_start"],
            "class_name": enc_cls["name"],
        })

    methods.sort(key=lambda x: x["start"])
    return methods


def _parse_harmony_patch_attr_args(args: list[str], var_types: dict[str, str]) -> dict[str, Any]:
    """解析单个 `[HarmonyPatch(...)]` 的参数，支持 `typeof`、`nameof`、`MethodType.*` 与参数数组。"""
    info: dict[str, Any] = {
        "type_name": None,
        "method_name": None,
        "method_type": None,
        "param_spec": None,
    }
    str_or_nameof_args: list[tuple[int, str, bool]] = []
    for idx, raw_arg in enumerate(args):
        a = raw_arg.strip()
        if not a:
            continue
        m_to = re.fullmatch(r"typeof\s*\(\s*([^)]+?)\s*\)", a)
        if m_to:
            info["type_name"] = m_to.group(1).strip()
            continue
        m_mt = re.fullmatch(r"(?:HarmonyLib\.)?MethodType\.([A-Za-z_]\w*)", a)
        if m_mt:
            info["method_type"] = m_mt.group(1)
            continue
        if "ArgumentType." in a:
            continue
        ps = _parse_param_types_expr(a, var_types)
        if ps is not None:
            info["param_spec"] = ps
            continue
        lit = _parse_string_literal(a)
        if lit is not None:
            str_or_nameof_args.append((idx, lit, True))
            continue
        nm = _parse_nameof(a)
        if nm is not None:
            str_or_nameof_args.append((idx, nm, False))
            continue

    if len(str_or_nameof_args) >= 2:
        if info["type_name"] is None:
            info["type_name"] = str_or_nameof_args[0][1]
            info["method_name"] = str_or_nameof_args[1][1]
        else:
            info["method_name"] = str_or_nameof_args[0][1]
    elif len(str_or_nameof_args) == 1:
        idx0, val0, is_lit = str_or_nameof_args[0]
        # Harmony 中仅 `[HarmonyPatch("TypeName", MethodType.Constructor|StaticConstructor, ...)]` 把首串作为类型名；
        # `[HarmonyPatch("MethodName", new[] { ... })]` 与 `[HarmonyPatch("MethodName", MethodType.Normal, ...)]` 首串均为方法名。
        if (
            info["type_name"] is None
            and is_lit
            and idx0 == 0
            and info["method_type"] in ("Constructor", "StaticConstructor")
        ):
            info["type_name"] = val0
        else:
            info["method_name"] = val0
    return info


def _extract_leading_attributes(
    clean_src: str,
    target_start: int,
    lit_spans: tuple[list[int], list[int]] | None = None,
) -> list[tuple[int, str]]:
    """提取紧邻声明 `target_start` 之前连续排列的 C# `[...]` 特性列表（按源码顺序，跳过字符串内括号）。"""
    if lit_spans is None:
        lit_spans = _compute_literal_spans(clean_src)
    attrs: list[tuple[int, str]] = []
    pos = target_start
    while pos > 0:
        while pos > 0 and clean_src[pos - 1].isspace():
            pos -= 1
        if pos <= 0 or clean_src[pos - 1] != "]" or _in_literal_spans(pos - 1, lit_spans):
            break
        end_idx = pos - 1
        j = end_idx - 1
        matched_start = -1
        paren_depth = 0
        brace_depth = 0
        while j >= 0:
            if not _in_literal_spans(j, lit_spans):
                ch = clean_src[j]
                if ch == ")":
                    paren_depth += 1
                elif ch == "(":
                    paren_depth = max(0, paren_depth - 1)
                elif ch == "}":
                    if paren_depth == 0 and brace_depth == 0:
                        break
                    brace_depth += 1
                elif ch == "{":
                    if paren_depth == 0 and brace_depth == 0:
                        break
                    brace_depth = max(0, brace_depth - 1)
                elif ch == ";" and paren_depth == 0 and brace_depth == 0:
                    break
                elif ch == "[" and paren_depth == 0 and brace_depth == 0 and _find_balanced_bracket_end(clean_src, j) == end_idx:
                    matched_start = j
                    break
            j -= 1
        if matched_start < 0:
            break
        attrs.append((matched_start, clean_src[matched_start:end_idx + 1]))
        pos = matched_start
    attrs.reverse()
    return attrs


def _compute_brace_scopes(body: str) -> list[tuple[int, int]]:
    """计算方法体内的所有 `{ ... }` 块区间 `(open_idx, close_idx)`（安全跳过字符串/字符字面量）。"""
    scopes: list[tuple[int, int]] = []
    stack: list[int] = []
    i = 0
    n = len(body)
    while i < n:
        nxt = _advance_cs_literal(body, i)
        if nxt > i:
            i = nxt
            continue
        ch = body[i]
        if ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            open_i = stack.pop()
            scopes.append((open_i, i))
        i += 1
    return scopes


def _enclosing_scope_end(pos: int, scopes: list[tuple[int, int]], body_len: int) -> int:
    best_end = body_len
    for s_open, s_close in scopes:
        if s_open < pos <= s_close and s_close < best_end:
            best_end = s_close
    return best_end


def verify_plugin_source(
    cs_path: Path,
    meta_index: MetadataIndex,
) -> dict[str, Any]:
    """对照 DLL 元数据静态核验 BepInEx/Harmony C# 插件的 Hook 与 AccessTools 反射契约。"""
    raw_src = cs_path.read_text(encoding="utf-8-sig")
    clean_src = _strip_cs_comments_preserving_lines(raw_src)
    lit_spans = _compute_literal_spans(clean_src)
    usings = _extract_cs_usings(clean_src)
    cs_classes = _extract_cs_classes(clean_src, lit_spans)
    cs_methods = _extract_cs_methods(clean_src, cs_classes, lit_spans)

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    verified_patches: list[dict[str, Any]] = []
    verified_reflections: list[dict[str, Any]] = []
    skipped_dynamic: int = 0

    def line_of(pos: int) -> int:
        return clean_src.count("\n", 0, pos) + 1

    def enclosing_method_of(pos: int) -> dict[str, Any] | None:
        best = None
        for cm in cs_methods:
            if cm["body_start"] <= pos <= cm["body_end"]:
                if best is None or (cm["body_end"] - cm["body_start"]) < (best["body_end"] - best["body_start"]):
                    best = cm
        return best

    # 1. 收集所有 PatchMethod(...) 与 [HarmonyPatch(...)] 声明
    # 支持共享 handler 绑定多个目标（不覆写）以及按类作用域隔离的 [HarmonyPatch] Prefix/Postfix 绑定
    handler_bindings_by_name: dict[str, list[tuple[dict[str, Any], dict[str, Any] | None]]] = defaultdict(list)
    handler_bindings_by_method_pos: dict[int, list[tuple[dict[str, Any], dict[str, Any] | None]]] = defaultdict(list)

    def _collect_local_type_vars(scope_src: str) -> dict[str, str]:
        tv: dict[str, str] = {}
        for m in re.finditer(
            r"\b(?:var|Type|System\.Type)\s+([A-Za-z_]\w*)\s*=\s*AccessTools\.TypeByName\s*\(\s*\"([^\"]+)\"\s*\)",
            scope_src,
        ):
            tv[m.group(1)] = m.group(2)
        for m in re.finditer(
            r"\b(?:var|Type|System\.Type)\s+([A-Za-z_]\w*)\s*=\s*typeof\s*\(\s*([^)]+?)\s*\)",
            scope_src,
        ):
            tv[m.group(1)] = m.group(2).strip()
        for m in re.finditer(
            r"\b(?:var|Type|System\.Type)\s+([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\s*(?:!=\s*null\s*\?\s*\2)?\s*\.GetNestedType\s*\(\s*\"([^\"]+)\"",
            scope_src,
        ):
            parent_t = tv.get(m.group(2))
            if parent_t:
                tv[m.group(1)] = f"{parent_t}/{m.group(3)}"
        return tv

    def _check_patch_target(
        source_kind: str,
        line_no: int,
        type_name: str,
        method_name: str,
        param_spec: list[str] | None,
        handlers: list[str],
        enclosing_name: str,
        bound_method_positions: list[int] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        tinfo = meta_index.resolve_type(type_name, usings=usings)
        if tinfo is None:
            if meta_index.is_external_unloaded_bcl(type_name):
                return None
            errors.append({
                "code": "MISSING_PATCH_TYPE",
                "file": str(cs_path),
                "line": line_no,
                "kind": source_kind,
                "target": f"{type_name}::{method_name}",
                "detail": f"目标类型 `{type_name}` 在已加载 DLL 元数据中不存在",
            })
            return None

        overloads = meta_index.find_methods(tinfo, method_name)
        if not overloads:
            errors.append({
                "code": "MISSING_PATCH_METHOD",
                "file": str(cs_path),
                "line": line_no,
                "kind": source_kind,
                "target": f"{tinfo['full_name']}::{method_name}",
                "detail": f"类型 `{tinfo['full_name']}` 中不存在方法 `{method_name}`",
            })
            return None

        matched_method: dict[str, Any] | None = None
        if param_spec is None:
            if len(overloads) > 1:
                sigs = [
                    "(" + ", ".join(p["type"] for p in (ov.get("params") or [])) + ")"
                    for ov in overloads
                ]
                errors.append({
                    "code": "AMBIGUOUS_PATCH_OVERLOAD",
                    "file": str(cs_path),
                    "line": line_no,
                    "kind": source_kind,
                    "target": f"{tinfo['full_name']}::{method_name}",
                    "detail": f"方法存在 {len(overloads)} 个重载但未指定参数类型数组：{'; '.join(sigs)}",
                })
                return None
            matched_method = overloads[0]
        else:
            type_gp = set(tinfo.get("generic_params") or [])
            matches = []
            for ov in overloads:
                ov_params = ov.get("params") or []
                if len(ov_params) != len(param_spec):
                    continue
                gp_set = type_gp | set(ov.get("generic_params") or [])
                if all(
                    meta_index.type_matches(exp, str(act.get("type") or ""), usings=usings, generic_params=gp_set)
                    for exp, act in zip(param_spec, ov_params)
                ):
                    matches.append(ov)
            if not matches:
                sigs = [
                    "(" + ", ".join(p["type"] for p in (ov.get("params") or [])) + ")"
                    for ov in overloads
                ]
                errors.append({
                    "code": "PATCH_SIGNATURE_MISMATCH",
                    "file": str(cs_path),
                    "line": line_no,
                    "kind": source_kind,
                    "target": f"{tinfo['full_name']}::{method_name}",
                    "detail": f"指定参数签名 ({', '.join(param_spec)}) 未命中任何重载；实有重载：{'; '.join(sigs)}",
                })
                return None
            matched_method = matches[0]

        verified_patches.append({
            "kind": source_kind,
            "line": line_no,
            "target": f"{tinfo['full_name']}::{method_name}",
            "param_count": len(matched_method.get("params") or []),
            "handlers": handlers,
        })
        for h in handlers:
            handler_bindings_by_name[h].append((tinfo, matched_method))
        for mpos in (bound_method_positions or []):
            handler_bindings_by_method_pos[mpos].append((tinfo, matched_method))

        # Tier 2 软告警：非平凡 .cctor() 类型在 Awake/早期手动挂载或 [HarmonyPatch] PatchAll 阶段直接 Patch 的风险提示
        if tinfo.get("has_non_trivial_cctor") and enclosing_name in ("Awake", "ApplyManualPatches", "Start", "Attribute"):
            warnings.append({
                "code": "CCTOR_AWAKE_HAZARD",
                "file": str(cs_path),
                "line": line_no,
                "target": f"{tinfo['full_name']}::{method_name}",
                "detail": (
                    f"类型 `{tinfo['full_name']}` 含有访问外部游戏类型/静态字段的 `.cctor()`，"
                    f"在 `{enclosing_name}` 阶段直接 Harmony.Patch 可能提前触发静态构造异常；"
                    "若其依赖尚未加载的数据表，建议延迟至数据加载 Postfix 挂载"
                ),
            })
        return tinfo, matched_method

    # 1a. 扫描 PatchMethod(...) 调用（跳过声明本身与字面量内假匹配）
    for m in re.finditer(r"\bPatchMethod\s*\(", clean_src):
        if _in_literal_spans(m.start(), lit_spans):
            continue
        before = clean_src[max(0, m.start() - 32):m.start()]
        if re.search(r"\bvoid\s+$", before):
            continue
        open_idx = m.end() - 1
        close_idx = _find_balanced_call_end(clean_src, open_idx)
        if close_idx < 0:
            continue
        args = _split_top_level_args(clean_src[open_idx + 1:close_idx])
        if len(args) < 2:
            continue
        t_name = _parse_string_literal(args[0])
        m_name = _parse_nameof(args[1])
        if not t_name or not m_name:
            continue
        enc = enclosing_method_of(m.start())
        scope_src = clean_src[enc["body_start"]:enc["body_end"]] if enc else clean_src
        local_tv = _collect_local_type_vars(scope_src)
        param_spec = _parse_param_types_expr(args[2], local_tv) if len(args) >= 3 else None
        handlers = []
        for h_arg in args[3:]:
            h_name = _parse_nameof(h_arg)
            if h_name and h_name != "null":
                handlers.append(h_name)
        _check_patch_target(
            "PatchMethod",
            line_of(m.start()),
            t_name,
            m_name,
            param_spec,
            handlers,
            enc["name"] if enc else "",
        )

    # 1b. 扫描类级与方法级 [HarmonyPatch(...)] 特性（支持 nameof / MethodType / 拆分特性 / Handler 绑定）
    def _parse_harmony_attrs(attr_list: list[tuple[int, str]]) -> tuple[dict[str, Any], int | None, bool]:
        merged: dict[str, Any] = {
            "type_name": None,
            "method_name": None,
            "method_type": None,
            "param_spec": None,
        }
        first_line: int | None = None
        has_patch = False
        for a_pos, a_text in attr_list:
            m_hp = re.match(r"^\[\s*HarmonyPatch\s*\(", a_text)
            if not m_hp:
                continue
            has_patch = True
            if first_line is None:
                first_line = line_of(a_pos)
            p_open = m_hp.end() - 1
            p_close = _find_balanced_call_end(a_text, p_open)
            if p_close < 0:
                continue
            args = _split_top_level_args(a_text[p_open + 1:p_close])
            parsed = _parse_harmony_patch_attr_args(args, {})
            for k in ("type_name", "method_name", "method_type", "param_spec"):
                if parsed[k] is not None:
                    merged[k] = parsed[k]
        return merged, first_line, has_patch

    def _resolve_effective_method(spec: dict[str, Any]) -> str | None:
        mt = spec.get("method_type")
        mn = spec.get("method_name")
        if mt == "Getter":
            return f"get_{mn}" if mn else None
        if mt == "Setter":
            return f"set_{mn}" if mn else None
        if mt == "Constructor":
            return ".ctor"
        if mt == "StaticConstructor":
            return ".cctor"
        if mn:
            return mn
        if spec.get("param_spec") is not None and spec.get("type_name"):
            return ".ctor"
        return None

    class_patch_spec: dict[int, dict[str, Any]] = {}
    for cls in cs_classes:
        cls_attrs = _extract_leading_attributes(clean_src, cls["start"], lit_spans)
        spec, fline, has_patch = _parse_harmony_attrs(cls_attrs)
        if not has_patch:
            continue
        class_patch_spec[cls["body_start"]] = spec
        eff_method = _resolve_effective_method(spec)
        if spec.get("type_name") and eff_method:
            cls_methods = [cm for cm in cs_methods if cm["class_body_start"] == cls["body_start"]]
            bound_pos: list[int] = []
            handler_names: list[str] = []
            for cm in cls_methods:
                m_attrs = _extract_leading_attributes(clean_src, cm["start"], lit_spans)
                has_h_attr = any(
                    re.match(r"^\[\s*Harmony(?:Prefix|Postfix|Finalizer)\b", at)
                    for _, at in m_attrs
                )
                if cm["name"] in ("Prefix", "Postfix", "Finalizer") or has_h_attr:
                    bound_pos.append(cm["start"])
                    handler_names.append(cm["name"])
            _check_patch_target(
                "HarmonyPatch",
                fline or cls["line"],
                spec["type_name"],
                eff_method,
                spec.get("param_spec"),
                [],
                "Attribute",
                bound_method_positions=bound_pos,
            )
            if verified_patches and handler_names and verified_patches[-1]["line"] == (fline or cls["line"]):
                verified_patches[-1]["handlers"] = handler_names

    for cm in cs_methods:
        m_attrs = _extract_leading_attributes(clean_src, cm["start"], lit_spans)
        mspec, fline, has_patch = _parse_harmony_attrs(m_attrs)
        if not has_patch:
            continue
        parent_spec = class_patch_spec.get(cm["class_body_start"]) or {}
        combined = {
            "type_name": mspec.get("type_name") or parent_spec.get("type_name"),
            "method_name": mspec.get("method_name") or parent_spec.get("method_name"),
            "method_type": mspec.get("method_type") or parent_spec.get("method_type"),
            "param_spec": mspec.get("param_spec") if mspec.get("param_spec") is not None else parent_spec.get("param_spec"),
        }
        eff_method = _resolve_effective_method(combined)
        if combined.get("type_name") and eff_method:
            _check_patch_target(
                "HarmonyPatch",
                fline or cm["line"],
                combined["type_name"],
                eff_method,
                combined.get("param_spec"),
                [],
                "Attribute",
                bound_method_positions=[cm["start"]],
            )
            if verified_patches and verified_patches[-1]["line"] == (fline or cm["line"]):
                verified_patches[-1]["handlers"] = [cm["name"]]

    # 2. 校验所有 AccessTools.TypeByName("...")
    for m in re.finditer(r"\bAccessTools\.TypeByName\s*\(\s*\"([^\"]+)\"\s*\)", clean_src):
        if _in_literal_spans(m.start(), lit_spans):
            continue
        t_name = m.group(1)
        tinfo = meta_index.resolve_type(t_name, usings=usings)
        if tinfo is None:
            if meta_index.is_external_unloaded_bcl(t_name):
                skipped_dynamic += 1
                continue
            errors.append({
                "code": "MISSING_TYPE_BY_NAME",
                "file": str(cs_path),
                "line": line_of(m.start()),
                "kind": "AccessTools.TypeByName",
                "target": t_name,
                "detail": f"AccessTools.TypeByName(\"{t_name}\") 在已加载 DLL 元数据中不存在",
            })
        else:
            verified_reflections.append({
                "kind": "TypeByName",
                "line": line_of(m.start()),
                "target": tinfo["full_name"],
            })

    # 公共辅助：校验单个 AccessTools.(Declared)?(Field|Property|Method) 调用（支持多目标、子类型动态检查与 ?? 回退链）
    def _verify_access_tools_in_scope(
        scope_src: str,
        scope_offset: int,
        *,
        initial_obj_vars: dict[str, list[str]],
        initial_type_vars: dict[str, tuple[list[str], bool]],
        skip_ranges: list[tuple[int, int]] | None = None,
    ) -> None:
        nonlocal skipped_dynamic
        scopes = _compute_brace_scopes(scope_src)
        body_len = len(scope_src)

        def in_skip(pos: int) -> bool:
            if _in_literal_spans(scope_offset + pos, lit_spans):
                return True
            if not skip_ranges:
                return False
            return any(a <= pos < b for a, b in skip_ranges)

        # 词法作用域绑定的变量表：var_name -> [(decl_pos, scope_end, values, is_dynamic)]
        obj_bindings: dict[str, list[tuple[int, int, list[str]]]] = defaultdict(list)
        type_bindings: dict[str, list[tuple[int, int, list[str], bool]]] = defaultdict(list)
        member_bindings: dict[str, list[tuple[int, int, list[str]]]] = defaultdict(list)

        for vn, tlist in initial_obj_vars.items():
            obj_bindings[vn].append((-1, body_len, list(tlist)))
        for vn, (tlist, is_dyn) in initial_type_vars.items():
            type_bindings[vn].append((-1, body_len, list(tlist), is_dyn))

        def lookup_obj(vn: str, pos: int) -> list[str]:
            best_pos = -2
            best_val: list[str] = []
            for dpos, send, val in obj_bindings.get(vn, []):
                if dpos < pos <= send and dpos >= best_pos:
                    best_pos = dpos
                    best_val = val
            return best_val

        def lookup_type_var(vn: str, pos: int) -> tuple[list[str], bool] | None:
            best_pos = -2
            best_val: tuple[list[str], bool] | None = None
            for dpos, send, val, is_dyn in type_bindings.get(vn, []):
                if dpos < pos <= send and dpos >= best_pos:
                    best_pos = dpos
                    best_val = (val, is_dyn)
            return best_val

        def lookup_member_var(vn: str, pos: int) -> list[str]:
            best_pos = -2
            best_val: list[str] = []
            for dpos, send, val in member_bindings.get(vn, []):
                if dpos < pos <= send and dpos >= best_pos:
                    best_pos = dpos
                    best_val = val
            return best_val

        def set_type_binding(vn: str, decl_pos: int, scope_end: int, val: list[str], is_dyn: bool) -> None:
            entries = type_bindings[vn]
            for idx, (dp, se, _v, _d) in enumerate(entries):
                if dp == decl_pos and se == scope_end:
                    entries[idx] = (dp, se, val, is_dyn)
                    return
            entries.append((decl_pos, scope_end, val, is_dyn))

        def set_obj_binding(vn: str, decl_pos: int, scope_end: int, val: list[str]) -> None:
            entries = obj_bindings[vn]
            for idx, (dp, se, _v) in enumerate(entries):
                if dp == decl_pos and se == scope_end:
                    entries[idx] = (dp, se, val)
                    return
            entries.append((decl_pos, scope_end, val))

        def set_member_binding(vn: str, decl_pos: int, scope_end: int, val: list[str]) -> None:
            entries = member_bindings[vn]
            for idx, (dp, se, _v) in enumerate(entries):
                if dp == decl_pos and se == scope_end:
                    entries[idx] = (dp, se, val)
                    return
            entries.append((decl_pos, scope_end, val))

        def resolve_type_expr(expr: str, pos: int) -> tuple[list[str], bool] | None:
            s = expr.strip()
            m_to = re.fullmatch(r"typeof\s*\(\s*([^)]+?)\s*\)", s)
            if m_to:
                return ([m_to.group(1).strip()], False)
            m_gt = re.fullmatch(r"([A-Za-z_]\w*)\s*\.GetType\s*\(\s*\)", s)
            if m_gt:
                ot = lookup_obj(m_gt.group(1), pos)
                return (ot, True) if ot else None
            return lookup_type_var(s, pos)

        def active_type_var_map(pos: int) -> dict[str, str]:
            out: dict[str, str] = {}
            for vn in type_bindings:
                res = lookup_type_var(vn, pos)
                if res and res[0]:
                    out[vn] = res[0][0]
            return out

        assign_type_by_name_re = re.compile(
            r"\b(?:var|Type|System\.Type)\s+([A-Za-z_]\w*)\s*=\s*AccessTools\.TypeByName\s*\(\s*\"([^\"]+)\"\s*\)"
        )
        assign_gettype_re = re.compile(
            r"\b(?:var|Type|System\.Type)\s+([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\s*\.GetType\s*\(\s*\)"
        )
        assign_typeof_re = re.compile(
            r"\b(?:var|Type|System\.Type)\s+([A-Za-z_]\w*)\s*=\s*typeof\s*\(\s*([^)]+?)\s*\)"
        )
        assign_nested_re = re.compile(
            r"\b(?:var|Type|System\.Type)\s+([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\s*(?:!=\s*null\s*\?\s*\2)?\s*\.GetNestedType\s*\(\s*\"([^\"]+)\""
        )
        assign_obj_alias_re = re.compile(
            r"\b(?:var|object)\s+([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\s*;"
        )
        assign_field_val_re = re.compile(
            r"\b(?:var|object|[A-Za-z_][\w.<>]*)\s+([A-Za-z_]\w*)\s*=\s*AccessTools\.(?:Declared)?(Field|Property)\s*\(\s*([^,]+?)\s*,\s*\"([^\"]+)\"\s*\)\s*\??\.GetValue\s*\("
        )
        assign_field_var_re = re.compile(
            r"\b(?:var|FieldInfo|PropertyInfo)\s+([A-Za-z_]\w*)\s*=\s*AccessTools\.(?:Declared)?(Field|Property)\s*\(\s*([^,]+?)\s*,\s*\"([^\"]+)\"\s*\)"
        )
        assign_from_member_var_re = re.compile(
            r"\b(?:var|object|[A-Za-z_][\w.<>]*)\s+([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\s*\??\.GetValue\s*\("
        )

        # 多轮作用域内局部类型收敛（互不污染兄弟代码块）
        for _ in range(3):
            for m in assign_type_by_name_re.finditer(scope_src):
                if in_skip(m.start()):
                    continue
                se = _enclosing_scope_end(m.start(), scopes, body_len)
                set_type_binding(m.group(1), m.start(), se, [m.group(2)], False)
            for m in assign_typeof_re.finditer(scope_src):
                if in_skip(m.start()):
                    continue
                se = _enclosing_scope_end(m.start(), scopes, body_len)
                set_type_binding(m.group(1), m.start(), se, [m.group(2).strip()], False)
            for m in assign_gettype_re.finditer(scope_src):
                if in_skip(m.start()):
                    continue
                ot = lookup_obj(m.group(2), m.start())
                if ot:
                    se = _enclosing_scope_end(m.start(), scopes, body_len)
                    set_type_binding(m.group(1), m.start(), se, ot, True)
            for m in assign_nested_re.finditer(scope_src):
                if in_skip(m.start()):
                    continue
                pt = lookup_type_var(m.group(2), m.start())
                if pt and pt[0]:
                    se = _enclosing_scope_end(m.start(), scopes, body_len)
                    set_type_binding(m.group(1), m.start(), se, [f"{p}/{m.group(3)}" for p in pt[0]], False)
            for m in assign_obj_alias_re.finditer(scope_src):
                if in_skip(m.start()):
                    continue
                src_t = lookup_obj(m.group(2), m.start())
                if src_t:
                    se = _enclosing_scope_end(m.start(), scopes, body_len)
                    set_obj_binding(m.group(1), m.start(), se, src_t)
            for m in assign_field_var_re.finditer(scope_src):
                if in_skip(m.start()):
                    continue
                var_name, kind, target_expr, mem_name = m.group(1), m.group(2), m.group(3), m.group(4)
                rt = resolve_type_expr(target_expr, m.start())
                if not rt:
                    continue
                cand_types, is_dyn = rt
                out_types: list[str] = []
                for tn in cand_types:
                    tinfo = meta_index.resolve_type(tn, usings=usings)
                    if tinfo is None:
                        continue
                    mem = (
                        meta_index.find_field(tinfo, mem_name, include_subtypes=is_dyn)
                        if kind == "Field"
                        else meta_index.find_property(tinfo, mem_name, include_subtypes=is_dyn)
                    )
                    if mem and mem.get("type") and str(mem["type"]) not in out_types:
                        out_types.append(str(mem["type"]))
                if out_types:
                    se = _enclosing_scope_end(m.start(), scopes, body_len)
                    set_member_binding(var_name, m.start(), se, out_types)
            for m in assign_from_member_var_re.finditer(scope_src):
                if in_skip(m.start()):
                    continue
                mt = lookup_member_var(m.group(2), m.start())
                if mt:
                    se = _enclosing_scope_end(m.start(), scopes, body_len)
                    set_obj_binding(m.group(1), m.start(), se, mt)
            for m in assign_field_val_re.finditer(scope_src):
                if in_skip(m.start()):
                    continue
                var_name, kind, target_expr, mem_name = m.group(1), m.group(2), m.group(3), m.group(4)
                rt = resolve_type_expr(target_expr, m.start())
                if not rt:
                    continue
                cand_types, is_dyn = rt
                out_types = []
                for tn in cand_types:
                    tinfo = meta_index.resolve_type(tn, usings=usings)
                    if tinfo is None:
                        continue
                    mem = (
                        meta_index.find_field(tinfo, mem_name, include_subtypes=is_dyn)
                        if kind == "Field"
                        else meta_index.find_property(tinfo, mem_name, include_subtypes=is_dyn)
                    )
                    if mem and mem.get("type") and str(mem["type"]) not in out_types:
                        out_types.append(str(mem["type"]))
                if out_types:
                    se = _enclosing_scope_end(m.start(), scopes, body_len)
                    set_obj_binding(var_name, m.start(), se, out_types)

        # 收集本作用域内所有 AccessTools.(Declared)?(Field|Property|Method) 调用并按 `??` 回退链分组
        calls: list[dict[str, Any]] = []
        for m in re.finditer(r"\bAccessTools\.(Declared)?(Field|Property|Method)\s*\(", scope_src):
            if in_skip(m.start()) or _in_literal_spans(scope_offset + m.start(), lit_spans):
                continue
            open_idx = m.end() - 1
            close_idx = _find_balanced_call_end(scope_src, open_idx)
            if close_idx < 0:
                continue
            calls.append({
                "start": m.start(),
                "end": close_idx,
                "declared_only": bool(m.group(1)),
                "kind": m.group(2),
                "full_kind": f"AccessTools.{m.group(1) or ''}{m.group(2)}",
                "args": _split_top_level_args(scope_src[open_idx + 1:close_idx]),
            })

        # 将形如 `AccessTools.Field(t, "a") ?? AccessTools.Field(t, "b")` 的空合并回退链归入同组
        groups: list[list[dict[str, Any]]] = []
        for c in calls:
            if groups:
                prev = groups[-1][-1]
                between = scope_src[prev["end"] + 1:c["start"]]
                if re.fullmatch(r"\s*\?\?\s*", between):
                    groups[-1].append(c)
                    continue
            groups.append([c])

        def evaluate_call(call: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
            """返回 ('verified', record) | ('skipped', None) | ('error', err_dict)。"""
            args = call["args"]
            if len(args) < 2:
                return ("skipped", None)
            target_expr = args[0]
            mem_name = _parse_string_literal(args[1])
            if not mem_name:
                return ("skipped", None)
            rt = resolve_type_expr(target_expr, call["start"])
            if not rt:
                return ("skipped", None)
            cand_type_names, is_dyn = rt

            resolved_tinfos: list[dict[str, Any]] = []
            for tn in cand_type_names:
                tinfo = meta_index.resolve_type(tn, usings=usings)
                if tinfo is None:
                    # 任一候选来自未加载外部程序集时保守跳过，守住零误报红线
                    return ("skipped", None)
                if is_dyn and (tinfo["full_name"] in _POLYMORPHIC_DYNAMIC_BASES or tinfo.get("is_interface")):
                    return ("skipped", None)
                resolved_tinfos.append(tinfo)

            if not resolved_tinfos:
                return ("skipped", None)

            abs_line = line_of(scope_offset + call["start"])
            kind = call["kind"]
            full_kind = call["full_kind"]
            declared_only = call["declared_only"]
            include_sub = is_dyn and not declared_only
            target_label = "|".join(t["full_name"] for t in resolved_tinfos)

            if kind == "Field":
                for tinfo in resolved_tinfos:
                    if meta_index.find_field(tinfo, mem_name, declared_only=declared_only, include_subtypes=include_sub) is not None:
                        return ("verified", {"kind": f"{'Declared' if declared_only else ''}Field", "line": abs_line, "target": f"{tinfo['full_name']}::{mem_name}"})
                return ("error", {
                    "code": "MISSING_FIELD",
                    "file": str(cs_path),
                    "line": abs_line,
                    "kind": full_kind,
                    "target": f"{target_label}::{mem_name}",
                    "detail": f"类型 `{target_label}` 及其继承链中不存在字段 `{mem_name}`（运行时将静默返回 null）",
                })

            if kind == "Property":
                for tinfo in resolved_tinfos:
                    if meta_index.find_property(tinfo, mem_name, declared_only=declared_only, include_subtypes=include_sub) is not None:
                        return ("verified", {"kind": f"{'Declared' if declared_only else ''}Property", "line": abs_line, "target": f"{tinfo['full_name']}::{mem_name}"})
                return ("error", {
                    "code": "MISSING_PROPERTY",
                    "file": str(cs_path),
                    "line": abs_line,
                    "kind": full_kind,
                    "target": f"{target_label}::{mem_name}",
                    "detail": f"类型 `{target_label}` 及其继承链中不存在属性 `{mem_name}`（运行时将静默返回 null）",
                })

            if kind == "Method":
                tv_map = active_type_var_map(call["start"])
                param_spec = _parse_param_types_expr(args[2], tv_map) if len(args) >= 3 else None
                generics_spec = _parse_param_types_expr(args[3], tv_map) if len(args) >= 4 else None

                any_exists = False
                last_err: dict[str, Any] | None = None
                for tinfo in resolved_tinfos:
                    ovs = meta_index.find_methods(tinfo, mem_name, declared_only=declared_only, include_subtypes=include_sub)
                    if not ovs:
                        continue
                    any_exists = True
                    if generics_spec is not None:
                        g_ovs = [ov for ov in ovs if int(ov.get("generic_arity") or 0) == len(generics_spec)]
                        if g_ovs:
                            ovs = g_ovs
                    if param_spec is None:
                        if len(ovs) == 1:
                            return ("verified", {"kind": f"{'Declared' if declared_only else ''}Method", "line": abs_line, "target": f"{tinfo['full_name']}::{mem_name}"})
                        sigs = ["(" + ", ".join(p["type"] for p in (ov.get("params") or [])) + ")" for ov in ovs]
                        last_err = {
                            "code": "AMBIGUOUS_METHOD_OVERLOAD",
                            "file": str(cs_path),
                            "line": abs_line,
                            "kind": full_kind,
                            "target": f"{tinfo['full_name']}::{mem_name}",
                            "detail": f"{full_kind} 未传参数签名但存在 {len(ovs)} 个重载：{'; '.join(sigs)}",
                        }
                    else:
                        type_gp = set(tinfo.get("generic_params") or [])
                        ok_ov = any(
                            len(ov.get("params") or []) == len(param_spec)
                            and all(
                                meta_index.type_matches(
                                    exp,
                                    str(act.get("type") or ""),
                                    usings=usings,
                                    generic_params=type_gp | set(ov.get("generic_params") or []),
                                )
                                for exp, act in zip(param_spec, ov.get("params") or [])
                            )
                            for ov in ovs
                        )
                        if ok_ov:
                            return ("verified", {"kind": f"{'Declared' if declared_only else ''}Method", "line": abs_line, "target": f"{tinfo['full_name']}::{mem_name}"})
                        sigs = ["(" + ", ".join(p["type"] for p in (ov.get("params") or [])) + ")" for ov in ovs]
                        last_err = {
                            "code": "METHOD_SIGNATURE_MISMATCH",
                            "file": str(cs_path),
                            "line": abs_line,
                            "kind": full_kind,
                            "target": f"{tinfo['full_name']}::{mem_name}",
                            "detail": f"指定参数签名 ({', '.join(param_spec)}) 未命中任何重载；实有重载：{'; '.join(sigs)}",
                        }

                if not any_exists:
                    return ("error", {
                        "code": "MISSING_METHOD",
                        "file": str(cs_path),
                        "line": abs_line,
                        "kind": full_kind,
                        "target": f"{target_label}::{mem_name}",
                        "detail": f"类型 `{target_label}` 及其继承链中不存在方法 `{mem_name}`（运行时将静默返回 null）",
                    })
                assert last_err is not None
                return ("error", last_err)

            return ("skipped", None)

        for grp in groups:
            results = [evaluate_call(c) for c in grp]
            if len(grp) == 1:
                st, payload = results[0]
                if st == "verified" and payload is not None:
                    verified_reflections.append(payload)
                elif st == "error" and payload is not None:
                    errors.append(payload)
                else:
                    skipped_dynamic += 1
            else:
                # `??` 回退链：至少一条命中即视为有效版本兼容兜底；全链皆错才报硬错
                verified_items = [p for st, p in results if st == "verified" and p is not None]
                if verified_items:
                    verified_reflections.extend(verified_items)
                elif any(st == "skipped" for st, _ in results):
                    skipped_dynamic += 1
                else:
                    for st, p in results:
                        if st == "error" and p is not None:
                            errors.append(p)

    # 3. 逐方法解析局部变量类型并校验 AccessTools.(Declared)?Field / Property / Method
    # 同时支持类级 static readonly Type 字段在方法内被引用
    method_body_ranges = [(cm["body_start"], cm["body_end"]) for cm in cs_methods]
    class_level_type_vars: dict[str, tuple[list[str], bool]] = {}
    for m in re.finditer(
        r"\b(?:Type|System\.Type)\s+([A-Za-z_]\w*)\s*=\s*(?:AccessTools\.TypeByName\s*\(\s*\"([^\"]+)\"\s*\)|typeof\s*\(\s*([^)]+?)\s*\))",
        clean_src,
    ):
        if any(a <= m.start() < b for a, b in method_body_ranges):
            continue
        tn = m.group(2) or (m.group(3).strip() if m.group(3) else None)
        if tn:
            class_level_type_vars[m.group(1)] = ([tn], False)

    for cm in cs_methods:
        body = clean_src[cm["body_start"]:cm["body_end"]]
        init_obj: dict[str, list[str]] = defaultdict(list)

        # 从方法显式声明的参数类型绑定对象变量（忽略 object）
        for p_type, p_name in cm["params"]:
            if p_type not in ("object", "System.Object"):
                init_obj[p_name].append(p_type)

        # 汇总所有绑定到本方法的 Harmony 目标（支持共享 Handler 多目标 + 类作用域 [HarmonyPatch]）
        bound_targets: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
        bound_targets.extend(handler_bindings_by_method_pos.get(cm["start"], []))
        bound_targets.extend(handler_bindings_by_name.get(cm["name"], []))

        if bound_targets:
            inst_types: list[str] = []
            ret_types: list[str] = []
            param_types_map: dict[str, list[str]] = defaultdict(list)
            for target_tinfo, target_method in bound_targets:
                fn = target_tinfo["full_name"]
                if fn not in inst_types:
                    inst_types.append(fn)
                if target_method is not None:
                    rt = str(target_method.get("return_type") or "")
                    if rt and rt != "System.Void" and rt not in ret_types:
                        ret_types.append(rt)
                    for tp in (target_method.get("params") or []):
                        tpn = str(tp.get("name") or "")
                        tpt = str(tp.get("type") or "")
                        if tpn and tpt and tpt not in param_types_map[tpn]:
                            param_types_map[tpn].append(tpt)

            init_obj["__instance"] = inst_types
            for _pt, p_name in cm["params"]:
                if p_name == "__instance":
                    init_obj["__instance"] = inst_types
                elif p_name == "__result" and ret_types:
                    init_obj["__result"] = ret_types
                elif p_name in param_types_map:
                    init_obj[p_name] = param_types_map[p_name]

        _verify_access_tools_in_scope(
            body,
            cm["body_start"],
            initial_obj_vars=dict(init_obj),
            initial_type_vars=dict(class_level_type_vars),
        )

    # 4. 校验方法体之外的类级字段初始化（如 `private static readonly FieldInfo _f = AccessTools.Field(typeof(T), "name");`）
    _verify_access_tools_in_scope(
        clean_src,
        0,
        initial_obj_vars={},
        initial_type_vars=dict(class_level_type_vars),
        skip_ranges=method_body_ranges,
    )

    return {
        "schema_version": 1,
        "plugin": str(cs_path),
        "ok": len(errors) == 0,
        "summary": {
            "verified_patches": len(verified_patches),
            "verified_reflections": len(verified_reflections),
            "skipped_dynamic": skipped_dynamic,
            "error_count": len(errors),
            "warning_count": len(warnings),
        },
        "errors": errors,
        "warnings": warnings,
        "verified_patches": verified_patches,
        "verified_reflections": verified_reflections,
    }


_BCL_DLL_PREFIXES = ("system.", "mono.", "microsoft.")
_BCL_DLL_EXACT = frozenset({"mscorlib.dll", "netstandard.dll", "system.dll"})


def _collect_managed_dlls(primary_dll: Path | None, managed_dir: Path | None, extra_dlls: list[Path]) -> list[Path]:
    dlls: list[Path] = []
    seen: set[str] = set()

    def add(p: Path) -> None:
        rp = str(p.resolve()).lower()
        if p.is_file() and rp not in seen:
            seen.add(rp)
            dlls.append(p.resolve())

    if primary_dll is not None:
        add(primary_dll)
    for ed in extra_dlls:
        add(ed)
    if managed_dir is not None and managed_dir.is_dir():
        # 优先载入游戏主程序集及常见 Unity/TMP/UI 程序集，再载入其余非 BCL DLL（覆盖 .asmdef 与第三方插件 DLL）
        preferred = (
            "Assembly-CSharp.dll",
            "Assembly-CSharp-firstpass.dll",
            "Unity.TextMeshPro.dll",
            "UnityEngine.UI.dll",
            "UnityEngine.CoreModule.dll",
            "UnityEngine.TextRenderingModule.dll",
            "UnityEngine.IMGUIModule.dll",
        )
        for name in preferred:
            add(managed_dir / name)
        for p in sorted(managed_dir.glob("*.dll"), key=lambda x: x.name.lower()):
            low = p.name.lower()
            if low in _BCL_DLL_EXACT or low.startswith(_BCL_DLL_PREFIXES):
                continue
            add(p)
    elif primary_dll is not None:
        sibling_dir = primary_dll.resolve().parent
        for name in ("Unity.TextMeshPro.dll", "UnityEngine.UI.dll", "UnityEngine.CoreModule.dll"):
            add(sibling_dir / name)
    return dlls


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------

def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def cmd_scan(args: argparse.Namespace) -> int:
    if args.from_raw:
        raw = json.loads(args.from_raw.read_text(encoding="utf-8-sig"))
    else:
        if not args.dll:
            raise SystemExit("`scan` 需要提供 `--dll <Assembly-CSharp.dll>` 或 `--from-raw <raw.json>`")
        cecil = find_mono_cecil(args.cecil, args.dll)
        raw = json.loads(
            run_cecil_action(
                cecil,
                "extract",
                dll_path=args.dll,
                extra_sinks=args.extra_ui_sink,
                loc_methods=args.loc_method,
            )
        )

    if args.out_raw:
        args.out_raw.parent.mkdir(parents=True, exist_ok=True)
        args.out_raw.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

    loc_keys = load_loc_keys_file(args.loc_keys_file) if args.loc_keys_file else None
    scene_census = json.loads(args.scene_census.read_text(encoding="utf-8-sig")) if args.scene_census else None
    baseline = json.loads(args.baseline_manifest.read_text(encoding="utf-8-sig")) if args.baseline_manifest else None

    report = analyze_scan_data(
        raw,
        loc_keys=loc_keys,
        scene_census=scene_census,
        baseline_manifest=baseline,
        extra_ui_sinks=args.extra_ui_sink,
        min_score=args.min_score,
    )
    s = report["summary"]
    print(
        f"Mono IL Scan: types={s['total_types']} methods={s['total_methods']} "
        f"ldstr={s['total_ldstr']} (accounting={s['accounting_sum']}/{s['total_ldstr']} ok={s['accounting_ok']})"
    )
    print(
        f"  Buckets: ui_candidates={s['ui_candidates_count']} log_or_debug={s['log_or_debug_count']} "
        f"loc_keys={s['loc_keys_count']} non_alpha={s['non_alpha_or_punct_count']} internal={s['internal_other_count']}"
    )
    if s["scene_runtime_overlap_count"]:
        print(f"  [WARN] Scene vs C# runtime UI overlaps: {s['scene_runtime_overlap_count']}")
    if s["ascii_sanitizer_warning_count"]:
        print(f"  [WARN] ASCII-only sanitizer regex hits (CJK stripping risk): {s['ascii_sanitizer_warning_count']}")
    if report["loc_audit"]:
        la = report["loc_audit"]
        print(
            f"  Loc calls: total={la['total_calls']} matched_literal={la['unique_matched_literal_keys']} "
            f"dynamic={la['dynamic_calls_count']} missing_literal={la['missing_literal_keys_count']}"
        )

    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
        print(f"Wrote scan report -> {args.out_json}")

    if not s["accounting_ok"]:
        print("ERROR: ldstr accounting invariant broken!", file=sys.stderr)
        return GATE_EXIT_CODE
    if args.fail_on_drift and s["drift_new_ui_candidates_count"] > 0:
        print(
            f"GATE FAILED: 检测到 {s['drift_new_ui_candidates_count']} 条基线未登记的新 UI 硬编码候选！",
            file=sys.stderr,
        )
        return GATE_EXIT_CODE
    return 0


def cmd_verify_plugin(args: argparse.Namespace) -> int:
    if args.metadata_json:
        meta = json.loads(args.metadata_json.read_text(encoding="utf-8-sig"))
    else:
        dlls = _collect_managed_dlls(args.dll, args.managed_dir, args.extra_dll)
        if not dlls:
            raise SystemExit("`verify-plugin` 需要提供 `--dll` / `--managed-dir` 或 `--metadata-json`")
        cecil = find_mono_cecil(args.cecil, dlls[0])
        meta = json.loads(run_cecil_action(cecil, "metadata", dll_list=dlls))

    if args.out_metadata:
        args.out_metadata.parent.mkdir(parents=True, exist_ok=True)
        args.out_metadata.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

    idx = MetadataIndex(meta)
    all_reports: list[dict[str, Any]] = []
    total_errors = 0
    total_warnings = 0

    for cs_path in args.plugin_cs:
        rep = verify_plugin_source(cs_path, idx)
        all_reports.append(rep)
        s = rep["summary"]
        total_errors += s["error_count"]
        total_warnings += s["warning_count"]
        status = "PASS" if rep["ok"] else "FAIL"
        print(
            f"[{status}] {cs_path.name}: patches={s['verified_patches']} "
            f"reflections={s['verified_reflections']} skipped_dynamic={s['skipped_dynamic']} "
            f"errors={s['error_count']} warnings={s['warning_count']}"
        )
        for err in rep["errors"]:
            print(f"  [ERROR:{err['code']}] {Path(err['file']).name}:{err['line']} {err['target']} -> {err['detail']}", file=sys.stderr)
        for warn in rep["warnings"]:
            print(f"  [WARN:{warn['code']}] {Path(warn['file']).name}:{warn['line']} {warn['target']} -> {warn['detail']}")

    if args.out_json:
        payload = all_reports[0] if len(all_reports) == 1 else {"schema_version": 1, "reports": all_reports}
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

    return GATE_EXIT_CODE if total_errors > 0 else 0


def cmd_disasm(args: argparse.Namespace) -> int:
    cecil = find_mono_cecil(args.cecil, args.dll)
    txt = run_cecil_action(cecil, "disasm", dll_path=args.dll, disasm_pattern=args.pattern)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(txt, encoding="utf-8", newline="\n")
        if txt.strip():
            print(f"Wrote disasm -> {args.out}")
        else:
            print(f"未找到匹配 `{args.pattern}` 的类型或方法（已写出空文件 -> {args.out}）。")
    else:
        if txt.strip():
            print(txt)
        else:
            print(f"未找到匹配 `{args.pattern}` 的类型或方法。")
    return 0


def cmd_callers(args: argparse.Namespace) -> int:
    if args.from_raw:
        raw = json.loads(args.from_raw.read_text(encoding="utf-8-sig"))
    else:
        if not args.dll:
            raise SystemExit("`callers` 需要提供 `--dll` 或 `--from-raw`")
        cecil = find_mono_cecil(args.cecil, args.dll)
        raw = json.loads(run_cecil_action(cecil, "extract", dll_path=args.dll))

    callers_map: dict[str, list[str]] = raw.get("callers") or {}
    pats = [p.strip().lower() for p in args.pattern.split(",") if p.strip()]
    matched_targets = 0
    for target, clist in sorted(callers_map.items()):
        t_low = target.lower()
        if any(p in t_low for p in pats):
            matched_targets += 1
            print(f"{target} ({len(clist)} callers):")
            for c in clist:
                print(f"  <- {c}")
    if matched_targets == 0:
        print(f"未找到匹配 `{args.pattern}` 的被调方法。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="全程序集 ldstr -> UI 汇点扫描、会计核平、场景覆写交叉检查与 ASCII 清洗告警")
    p_scan.add_argument("--dll", type=Path, default=None, help="目标 Assembly-CSharp.dll 路径")
    p_scan.add_argument("--cecil", type=Path, default=None, help="Mono.Cecil.dll 路径（也可设 MONO_CECIL_DLL 或自动探测 BepInEx/core、tools/local_tools 与 NuGet 缓存）")
    p_scan.add_argument("--from-raw", type=Path, default=None, help="离线直读先前导出的 raw IL JSON")
    p_scan.add_argument("--extra-ui-sink", action="append", default=[], help="追加项目自定义 UI 汇点（Type::Method 或 Type 或 Method）")
    p_scan.add_argument("--loc-method", action="append", default=[], help="本地化查询入口（如 LocManager::GetText，可重复）")
    p_scan.add_argument("--loc-keys-file", type=Path, default=None, help="译文键表（TSV/CSV/JSON），用于核验缺失字面量键")
    p_scan.add_argument("--scene-census", type=Path, default=None, help="场景静态文本清单 JSON，交叉检查 C# 运行时覆写")
    p_scan.add_argument("--baseline-manifest", type=Path, default=None, help="已审基线 JSON（含 known_ldstr），检测更新漂移")
    p_scan.add_argument("--fail-on-drift", action="store_true", help="配合 --baseline-manifest，有新增未登记 UI 候选时退码 2")
    p_scan.add_argument("--min-score", type=int, default=15, help="UI 候选最低分阈值（默认 15）")
    p_scan.add_argument("--out-raw", type=Path, default=None, help="导出原始 IL JSON（供复用或离线分析）")
    p_scan.add_argument("--out-json", type=Path, default=None, help="导出扫描报告 JSON")
    p_scan.set_defaults(func=cmd_scan)

    p_ver = sub.add_parser("verify-plugin", help="第 1 层硬门禁：对照 DLL 元数据核验 Harmony Patch 与 AccessTools 反射契约")
    p_ver.add_argument("--plugin-cs", type=Path, action="append", required=True, help="待验 C# 插件源码（可重复）")
    p_ver.add_argument("--dll", type=Path, default=None, help="主游戏程序集（如 Assembly-CSharp.dll）")
    p_ver.add_argument("--managed-dir", type=Path, default=None, help="游戏 Managed 目录（自动加载常用 Unity/TMP/游戏 DLL）")
    p_ver.add_argument("--extra-dll", type=Path, action="append", default=[], help="额外程序集 DLL（可重复）")
    p_ver.add_argument("--cecil", type=Path, default=None, help="Mono.Cecil.dll 路径")
    p_ver.add_argument("--metadata-json", type=Path, default=None, help="离线直读先前导出的元数据 JSON")
    p_ver.add_argument("--out-metadata", type=Path, default=None, help="可选导出提取出的 DLL 元数据 JSON")
    p_ver.add_argument("--out-json", type=Path, default=None, help="导出校验报告 JSON")
    p_ver.set_defaults(func=cmd_verify_plugin)

    p_dis = sub.add_parser("disasm", help="按 Type 或 Type.Method 精确反汇编 IL 指令")
    p_dis.add_argument("--dll", type=Path, required=True, help="目标程序集 DLL")
    p_dis.add_argument("--cecil", type=Path, default=None, help="Mono.Cecil.dll 路径")
    p_dis.add_argument("--pattern", required=True, help="逗号分隔的 Type、Type.Method 或 Type::Method 模式")
    p_dis.add_argument("--out", type=Path, default=None, help="可选输出文件路径")
    p_dis.set_defaults(func=cmd_disasm)

    p_cal = sub.add_parser("callers", help="查询指定 UI 汇点/公共入口的全程序集调用方")
    p_cal.add_argument("--dll", type=Path, default=None, help="目标程序集 DLL")
    p_cal.add_argument("--cecil", type=Path, default=None, help="Mono.Cecil.dll 路径")
    p_cal.add_argument("--from-raw", type=Path, default=None, help="离线直读 raw IL JSON")
    p_cal.add_argument("--pattern", required=True, help="逗号分隔的被调方法子串（如 PopupMenu::Show,OnSelectOption）")
    p_cal.set_defaults(func=cmd_callers)

    return ap


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
