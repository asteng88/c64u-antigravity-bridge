# C64U Studio — Build Error Feedback Log

Automatically appended whenever a build, assembly, C compilation, Python-to-6502 transpilation,
or `build.py` asset step fails. Feed this log back into C64U Studio development to tighten
prompts, transpiler rules, linter checks, and toolchain templates over time.

---

## [2026-12-15 04:57:49 UTC] 6502 ASM COMPILE — `syntax_error`
- **Timestamp**: `2026-12-15 04:57:49 UTC`
- **Stage**: `6502 ASM COMPILE`
- **Category**: `syntax_error`
- **Language**: `asm`
- **File**: `(unsaved buffer)` (line `5`)
- **AI Context**: `agy | model=gemini-4-neon-high | effort=high`

### Diagnostics
```text
//------------------------------------------------------
//------------------------------------------------------
//         Kick Assembler v5.25 by Mads Nielsen         
//------------------------------------------------------
//------------------------------------------------------
Output dir: C:\Users\asten\AppData\Local\Temp
parsing
Got 11 errors and 0 warnings while executing:
  (C:\Users\asten\AppData\Local\Temp\tmpcr6ewzhn.asm 5:28) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmpcr6ewzhn.asm 15:22) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmpcr6ewzhn.asm 38:22) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmpcr6ewzhn.asm 61:22) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmpcr6ewzhn.asm 84:22) Error: Syntax error
  ...

// C64U Studio Sprite Export: Sprites $3000-$3240 (MULTICOLOR, 24x21)
// Frames: 10 | FPS: 8
// ====================================================================
setup_Sprites $3000-$3240_colors:
                           ^

Error: Syntax error
at line 5, column 28 in tmpcr6ewzhn.asm
```

### Source Context (around line 5)
```asm
      1 | // ====================================================================
      2 | // C64U Studio Sprite Export: Sprites $3000-$3240 (MULTICOLOR, 24x21)
      3 | // Frames: 10 | FPS: 8
      4 | // ====================================================================
>>    5 | setup_Sprites $3000-$3240_colors:
      6 |     lda #$0a
      7 |     sta $d027  // Sprite 0 main color
      8 |     lda #$01
      9 |     sta $d025  // Multicolor shared 1
```

---

## [2026-12-15 04:58:43 UTC] BUILD GAME COMPILE — `build_error`
- **Timestamp**: `2026-12-15 04:58:43 UTC`
- **Stage**: `BUILD GAME COMPILE`
- **Category**: `build_error`
- **Language**: `asm`
- **File**: `P:\c64u-antigravity-bridge\game_dev\dodgeball_88\dodgeball_88.asm`
- **AI Context**: `agy | model=gemini-4-neon-high | effort=high`

### Diagnostics
```text
building DODGEBALL  88: 1 steps
  [asm] Output dir: P:\c64u-antigravity-bridge\game_dev\dodgeball_88
  [asm] parsing
  [asm] flex pass 1
  [asm] flex pass 2
  [asm] flex pass 3
  [asm] Output pass
  [asm] Writing prg file: P:\c64u-antigravity-bridge\game_dev\dodgeball_88\dodgeball_88.prg
  [asm] Memory Map
  [asm] ----------
  [asm] Default-segment:
  [asm]   $0801-$080c Basic
  [asm]   $080e-$080d Basic End
  [asm]   $0810-$65c2 dodgeball_88 Machine Code
  [asm] Writing Symbol file: dodgeball_88.sym
wrote dodgeball_88.prg: 24004 bytes
wrote dodgeball_88.cfg: 695 bytes
  [gamecheck] Game check: dodgeball_88.prg, 300 frames [1 MHz Stock Compatibility Mode]
  [gamecheck] frame 1: CRASH: BRK at $EC22
  [gamecheck] C64U 1.2.1 Monitor Hint: break into built-in monitor -> `d 0801` / `m 0400 04FF`
  [gamecheck] wrote dodgeball_88_check.txt
game check found problems (see the [gamecheck] lines above)
```

---

## [2026-12-17 01:46:18 UTC] 6502 ASM COMPILE — `syntax_error`
- **Timestamp**: `2026-12-17 01:46:18 UTC`
- **Stage**: `6502 ASM COMPILE`
- **Category**: `syntax_error`
- **Language**: `asm`
- **File**: `(unsaved buffer)` (line `5`)
- **AI Context**: `agy | model=gemini-4-neon-high | effort=high`

### Diagnostics
```text
//------------------------------------------------------
//------------------------------------------------------
//         Kick Assembler v5.25 by Mads Nielsen         
//------------------------------------------------------
//------------------------------------------------------
Output dir: C:\Users\asten\AppData\Local\Temp
parsing
Got 12 errors and 0 warnings while executing:
  (C:\Users\asten\AppData\Local\Temp\tmp5yd88roo.asm 5:28) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmp5yd88roo.asm 15:22) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmp5yd88roo.asm 38:22) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmp5yd88roo.asm 61:22) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmp5yd88roo.asm 84:22) Error: Syntax error
  ...

// C64U Studio Sprite Export: Sprites $3000-$3280 (MULTICOLOR, 24x21)
// Frames: 11 | FPS: 8
// ====================================================================
setup_Sprites $3000-$3280_colors:
                           ^

Error: Syntax error
at line 5, column 28 in tmp5yd88roo.asm
```

### Source Context (around line 5)
```asm
      1 | // ====================================================================
      2 | // C64U Studio Sprite Export: Sprites $3000-$3280 (MULTICOLOR, 24x21)
      3 | // Frames: 11 | FPS: 8
      4 | // ====================================================================
>>    5 | setup_Sprites $3000-$3280_colors:
      6 |     lda #$0a
      7 |     sta $d027  // Sprite 0 main color
      8 |     lda #$01
      9 |     sta $d025  // Multicolor shared 1
```

---

## [2026-12-17 01:46:44 UTC] 6502 ASM COMPILE — `syntax_error`
- **Timestamp**: `2026-12-17 01:46:44 UTC`
- **Stage**: `6502 ASM COMPILE`
- **Category**: `syntax_error`
- **Language**: `asm`
- **File**: `(unsaved buffer)` (line `5`)
- **AI Context**: `agy | model=gemini-4-neon-high | effort=high`

### Diagnostics
```text
//------------------------------------------------------
//------------------------------------------------------
//         Kick Assembler v5.25 by Mads Nielsen         
//------------------------------------------------------
//------------------------------------------------------
Output dir: C:\Users\asten\AppData\Local\Temp
parsing
Got 12 errors and 0 warnings while executing:
  (C:\Users\asten\AppData\Local\Temp\tmpqajczsji.asm 5:28) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmpqajczsji.asm 15:22) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmpqajczsji.asm 38:22) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmpqajczsji.asm 61:22) Error: Syntax error
  (C:\Users\asten\AppData\Local\Temp\tmpqajczsji.asm 84:22) Error: Syntax error
  ...

// C64U Studio Sprite Export: Sprites $3000-$3280 (MULTICOLOR, 24x21)
// Frames: 11 | FPS: 8
// ====================================================================
setup_Sprites $3000-$3280_colors:
                           ^

Error: Syntax error
at line 5, column 28 in tmpqajczsji.asm
```

### Source Context (around line 5)
```asm
      1 | // ====================================================================
      2 | // C64U Studio Sprite Export: Sprites $3000-$3280 (MULTICOLOR, 24x21)
      3 | // Frames: 11 | FPS: 8
      4 | // ====================================================================
>>    5 | setup_Sprites $3000-$3280_colors:
      6 |     lda #$0a
      7 |     sta $d027  // Sprite 0 main color
      8 |     lda #$01
      9 |     sta $d025  // Multicolor shared 1
```

---

## [2026-12-17 01:47:27 UTC] BUILD GAME COMPILE — `build_error`
- **Timestamp**: `2026-12-17 01:47:27 UTC`
- **Stage**: `BUILD GAME COMPILE`
- **Category**: `build_error`
- **Language**: `asm`
- **File**: `P:\c64u-antigravity-bridge\game_dev\dodgeball_88\dodgeball_88.asm`
- **AI Context**: `agy | model=gemini-4-neon-high | effort=high`

### Diagnostics
```text
building DODGEBALL  88: 1 steps
  [asm] Output dir: P:\c64u-antigravity-bridge\game_dev\dodgeball_88
  [asm] parsing
  [asm] flex pass 1
  [asm] flex pass 2
  [asm] flex pass 3
  [asm] Output pass
  [asm] Writing prg file: P:\c64u-antigravity-bridge\game_dev\dodgeball_88\dodgeball_88.prg
  [asm] Memory Map
  [asm] ----------
  [asm] Default-segment:
  [asm]   $0801-$080c Basic
  [asm]   $080e-$080d Basic End
  [asm]   $0810-$65c2 dodgeball_88 Machine Code
  [asm] Writing Symbol file: dodgeball_88.sym
wrote dodgeball_88.prg: 24004 bytes
wrote dodgeball_88.cfg: 695 bytes
  [gamecheck] Game check: dodgeball_88.prg, 300 frames [1 MHz Stock Compatibility Mode]
  [gamecheck] frame 1: CRASH: BRK at $EC22
  [gamecheck] C64U 1.2.1 Monitor Hint: break into built-in monitor -> `d 0801` / `m 0400 04FF`
  [gamecheck] wrote dodgeball_88_check.txt
game check found problems (see the [gamecheck] lines above)
```

---

## [2026-12-17 01:48:29 UTC] BUILD GAME COMPILE — `build_error`
- **Timestamp**: `2026-12-17 01:48:29 UTC`
- **Stage**: `BUILD GAME COMPILE`
- **Category**: `build_error`
- **Language**: `asm`
- **File**: `P:\c64u-antigravity-bridge\game_dev\dodgeball_88\dodgeball_88.asm`
- **AI Context**: `agy | model=gemini-4-neon-high | effort=high`

### Diagnostics
```text
building DODGEBALL  88: 1 steps
  [asm] Output dir: P:\c64u-antigravity-bridge\game_dev\dodgeball_88
  [asm] parsing
  [asm] flex pass 1
  [asm] flex pass 2
  [asm] flex pass 3
  [asm] Output pass
  [asm] Writing prg file: P:\c64u-antigravity-bridge\game_dev\dodgeball_88\dodgeball_88.prg
  [asm] Memory Map
  [asm] ----------
  [asm] Default-segment:
  [asm]   $0801-$080c Basic
  [asm]   $080e-$080d Basic End
  [asm]   $0810-$65c2 dodgeball_88 Machine Code
  [asm] Writing Symbol file: dodgeball_88.sym
wrote dodgeball_88.prg: 24004 bytes
wrote dodgeball_88.cfg: 695 bytes
  [gamecheck] Game check: dodgeball_88.prg, 300 frames [1 MHz Stock Compatibility Mode]
  [gamecheck] frame 1: CRASH: BRK at $EC22
  [gamecheck] C64U 1.2.1 Monitor Hint: break into built-in monitor -> `d 0801` / `m 0400 04FF`
  [gamecheck] wrote dodgeball_88_check.txt
game check found problems (see the [gamecheck] lines above)
```

---

## [2026-12-17 01:57:26 UTC] BUILD GAME COMPILE — `build_error`
- **Timestamp**: `2026-12-17 01:57:26 UTC`
- **Stage**: `BUILD GAME COMPILE`
- **Category**: `build_error`
- **Language**: `asm`
- **File**: `P:\c64u-antigravity-bridge\game_dev\dodgeball_88\dodgeball_88.asm`
- **AI Context**: `agy | model=gemini-4-neon-high | effort=high`

### Diagnostics
```text
building DODGEBALL  88: 1 steps
  [asm] Output dir: P:\c64u-antigravity-bridge\game_dev\dodgeball_88
  [asm] parsing
  [asm] flex pass 1
  [asm] flex pass 2
  [asm] flex pass 3
  [asm] Output pass
  [asm] Writing prg file: P:\c64u-antigravity-bridge\game_dev\dodgeball_88\dodgeball_88.prg
  [asm] Memory Map
  [asm] ----------
  [asm] Default-segment:
  [asm]   $0801-$080c Basic
  [asm]   $080e-$080d Basic End
  [asm]   $0810-$65c2 dodgeball_88 Machine Code
  [asm] Writing Symbol file: dodgeball_88.sym
wrote dodgeball_88.prg: 24004 bytes
wrote dodgeball_88.cfg: 695 bytes
  [gamecheck] Game check: dodgeball_88.prg, 300 frames [1 MHz Stock Compatibility Mode]
  [gamecheck] frame 1: CRASH: BRK at $EC22
  [gamecheck] C64U 1.2.1 Monitor Hint: break into built-in monitor -> `d 0801` / `m 0400 04FF`
  [gamecheck] wrote dodgeball_88_check.txt
game check found problems (see the [gamecheck] lines above)
```

---
