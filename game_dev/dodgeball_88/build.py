"""
DODGEBALL  88 — Made For U(ltimate) build manifest (load in C64U Studio and press F7).

Targets Commodore 64 Ultimate enhancements (REU + optional Turbo registers)
while validating 1 MHz stock compatibility via `CHECK_1MHZ = True`.
"""
TITLE = "DODGEBALL  88"
CHECK_1MHZ = True
TITLE_CONFIG = {
    "video_standard": "PAL",
    "sid_model": "6581",
    "joystick_port": 2,
    "cpu_speed_mhz": 1,
    "turbo_control": "U64 Turbo Registers",
    "badline_timing": True,
    "reu_enabled": True,
    "reu_size": "512 KB",
    "cartridge_preference": "Auto",
}
STEPS = [
    ("asm", "dodgeball_88.asm"),
]
