BasicUpstart2(start)

* = $0810 "Radio Star SID Symphony"

// ==============================================================================
// VIDEO KILLED THE RADIO STAR - THE BUGGLES (1979)
// C64 ULTIMATE SID COVER - REFINED EDITION
// Target Assembler: KickAssembler v5.x   |   MOS 6510 / VIC-II / SID 6581-8580
//
// SOUND
//  * Hard restart (ADSR zeroed + gate off 2 frames before every new note/hit)
//    kills the SID "ADSR delay bug" so every note speaks on time.
//  * Lead: 2 frames of sawtooth bite morphing into a swept pulse wave, with
//    delayed triangle vibrato scaled to the pitch (1/4 semitone at any note).
//  * Chords: 50Hz triad arpeggio, re-struck on every chord hit, routed through
//    the resonant low-pass filter with a per-hit "wah" filter envelope.
//  * Voice 3: pulse bass with slow PWM + wavetable kick / snare / hi-hat.
// VISUALS
//  * Raster-split smooth scroller (38-column fine scroll on row 24 only).
//  * 32-band pitch spectrum with 1/8-character resolution and a mirror floor.
//  * Sub-character VU meters driven by envelope models (real ENV3 for voice 3).
//  * Live note / chord / drum names, section, score bar, beat dots, progress.
//  * Rainbow header bands and a light sweep across the title.
// ==============================================================================

// ---------------------------------------------------------------- zero page
.const ZP_PTR       = $fb        // $fb/$fc  screen pointer
.const ZP_COL       = $fd        // $fd/$fe  colour pointer (init only)
.const ZP_SEQ       = $fd        // $fd/$fe  sequence pointer (music only)
.const ZP_SRC       = $22        // $22/$23  static text source (init only)

// ---------------------------------------------------------------- hardware
.const SID_BASE         = $d400
.const SID_V1_FREQ_LO   = $d400
.const SID_V1_FREQ_HI   = $d401
.const SID_V1_PW_LO     = $d402
.const SID_V1_PW_HI     = $d403
.const SID_V1_CTRL      = $d404
.const SID_V1_AD        = $d405
.const SID_V1_SR        = $d406
.const SID_V2_FREQ_LO   = $d407
.const SID_V2_FREQ_HI   = $d408
.const SID_V2_PW_LO     = $d409
.const SID_V2_PW_HI     = $d40a
.const SID_V2_CTRL      = $d40b
.const SID_V2_AD        = $d40c
.const SID_V2_SR        = $d40d
.const SID_V3_FREQ_LO   = $d40e
.const SID_V3_FREQ_HI   = $d40f
.const SID_V3_PW_LO     = $d410
.const SID_V3_PW_HI     = $d411
.const SID_V3_CTRL      = $d412
.const SID_V3_AD        = $d413
.const SID_V3_SR        = $d414
.const SID_FLT_LO       = $d415
.const SID_FLT_HI       = $d416
.const SID_FLT_RES      = $d417
.const SID_VOLUME       = $d418
.const SID_ENV3         = $d41c

.const VIC_CTRL1        = $d011
.const VIC_RASTER       = $d012
.const VIC_CTRL2        = $d016
.const VIC_MEM          = $d018
.const VIC_IRQ_STATUS   = $d019
.const VIC_IRQ_CTRL     = $d01a
.const VIC_BORDER       = $d020
.const VIC_BG           = $d021

.const SCREEN_RAM       = $0400
.const COLOR_RAM        = $d800

// ---------------------------------------------------------------- timing
.const TOTAL_STEPS      = 320
// Build for PAL by default. Set true and rebuild for NTSC.
.const NTSC             = false
.const SID_CLOCK        = NTSC ? 1022727 : 985248
.const FRAME_RATE       = NTSC ? 59.826 : 50.125
.const BPM              = 131
// 16-bit phase accumulator: four sixteenth-note steps per quarter note.
.const STEP_RATE        = round(BPM * 4 * 65536 / (60 * FRAME_RATE))
.const HR_WINDOW        = STEP_RATE * 2     // hard restart 2 frames ahead

// ---------------------------------------------------------------- instruments
.const LEAD_AD          = $09
.const LEAD_SR          = $a5
.const CHORD_AD         = $07
.const CHORD_SR         = $53
.const BASS_AD          = $06
.const BASS_SR          = $93
.const VIB_DELAY        = 14
.const FILTER_HIT       = $30

// ---------------------------------------------------------------- layout
.const NAME_X           = 6
.const VU_X             = 11
.const SPEC_X           = 4
.const SPEC_COLS        = 32
.const SPEC_BOTTOM      = 20       // bars grow upward from row 20 to row 13
.const SCROLL_ROW       = 24
.const SCROLL_SPEED     = 2
.const IRQ_SPLIT_LINE   = $ec      // row 24 starts at raster $f3
.const IRQ_MAIN_LINE    = $fc      // row 24 ends at raster $fa

.encoding "screencode_upper"

// ---------------------------------------------------------------- build-time data
.var upChars    = List().add($20,$64,$6f,$79,$62,$f8,$f7,$e3,$a0)  // lower n/8 blocks
.var dnChars    = List().add($20,$63,$77,$78,$e2,$f9,$ef,$e4,$a0)  // upper n/8 blocks
.var specColors = List().add($06,$0e,$0e,$03,$03,$0d,$07,$01)      // bottom -> top
.var bandList   = List().add($06,$0e,$03,$0d,$01,$0d,$03,$0e,$06,$04,$0a,$07,$01,$07,$0a,$04)
.var shineCols  = List().add($03,$0d,$01,$0d,$03)
.var fadeCols   = List().add($0b,$0b,$0c,$0c,$0f,$0f)
.var nnA        = List().add(3,3,4,4,5,6,6,7,7,1,1,2)              // C C D D E F F G G A A B
.var nnB        = List().add($2d,$23,$2d,$23,$2d,$2d,$23,$2d,$23,$2d,$23,$2d)

// Index 0=C0, 57=A4=440 Hz. Upper unused octaves saturate at the 16-bit limit.
.function sidPitch(n) {
    .return min(65535, round(440 * pow(2, (n-57)/12.0) * 16777216 / SID_CLOCK))
}

// X = note index -> 3-character note name at (row, NAME_X)
.macro PutNote(row) {
    lda note_c1,x
    sta SCREEN_RAM + row*40 + NAME_X
    lda note_c2,x
    sta SCREEN_RAM + row*40 + NAME_X + 1
    lda note_oct,x
    sta SCREEN_RAM + row*40 + NAME_X + 2
}

// A = colour -> label/name (cols 1-10) and info text (cols 29-38) of a row
.macro PaintStrip(row) {
    ldx #9
!:  sta COLOR_RAM + row*40 + 1,x
    sta COLOR_RAM + row*40 + 29,x
    dex
    bpl !-
}

// ==============================================================================
// Entry
// ==============================================================================
start:
    sei
    cld
    lda #$00
    sta VIC_BORDER
    sta VIC_BG
    lda #$1b
    sta VIC_CTRL1
    lda #$08
    sta VIC_CTRL2
    lda #$15
    sta VIC_MEM

    // Silence the SID
    ldx #$18
    lda #$00
clear_sid:
    sta SID_BASE,x
    dex
    bpl clear_sid

    // Clear screen, dark grey colour RAM
    ldx #$00
clear_screen:
    lda #$20
    sta SCREEN_RAM,x
    sta SCREEN_RAM+$100,x
    sta SCREEN_RAM+$200,x
    sta SCREEN_RAM+$2e8,x
    lda #$0b
    sta COLOR_RAM,x
    sta COLOR_RAM+$100,x
    sta COLOR_RAM+$200,x
    sta COLOR_RAM+$2e8,x
    inx
    bne clear_screen

    jsr build_screen

    // SID global setup: low-pass, volume 15, resonance 10, filter voice 2 only
    lda #$1f
    sta SID_VOLUME
    lda #$a2
    sta SID_FLT_RES
    lda #$00
    sta SID_FLT_LO
    lda #$50
    sta SID_FLT_HI
    lda #$08
    sta SID_V1_PW_HI
    sta SID_V2_PW_HI
    sta SID_V3_PW_HI

    // Step zero plays immediately
    jsr play_current_step

    // Raster IRQ chain: split (scroller) -> main (music + visuals)
    lda #$7f
    sta $dc0d
    sta $dd0d
    lda $dc0d
    lda $dd0d
    lda #<irq_split
    sta $0314
    lda #>irq_split
    sta $0315
    lda #IRQ_SPLIT_LINE
    sta VIC_RASTER
    lda VIC_CTRL1
    and #$7f
    sta VIC_CTRL1
    lda #$01
    sta VIC_IRQ_CTRL
    lda #$ff
    sta VIC_IRQ_STATUS
    cli

main_loop:
    jmp main_loop

// ==============================================================================
// IRQ 1: just above the scroller row - fine scroll + 38 columns
// ==============================================================================
irq_split:
    lda scroll_x
    sta VIC_CTRL2
    lda #<irq_main
    sta $0314
    lda #>irq_main
    sta $0315
    lda #IRQ_MAIN_LINE
    sta VIC_RASTER
    lda #$01
    sta VIC_IRQ_STATUS
    jmp $ea81

// ==============================================================================
// IRQ 2: below the scroller - restore 40 columns, run the frame
// ==============================================================================
irq_main:
    lda #$08
    sta VIC_CTRL2
    lda #<irq_split
    sta $0314
    lda #>irq_split
    sta $0315
    lda #IRQ_SPLIT_LINE
    sta VIC_RASTER
    lda #$01
    sta VIC_IRQ_STATUS

    jsr update_scroller
    jsr music_play
    jsr update_visuals
    jmp $ea81

// ==============================================================================
// MUSIC PLAYER (once per frame)
// ==============================================================================
music_play:
    jsr update_drum             // advance a running drum before any new hit

    clc
    lda tempo_lo
    adc #<STEP_RATE
    sta tempo_lo
    lda tempo_hi
    adc #>STEP_RATE
    sta tempo_hi
    bcc mp_no_step

    jsr calc_next_index
    lda rd_lo
    sta step_lo
    lda rd_hi
    sta step_hi
    jsr play_current_step
    jmp mp_modulate

mp_no_step:
    // Will a step start within the next two frames? Then hard-restart now.
    clc
    lda tempo_lo
    adc #<HR_WINDOW
    lda tempo_hi
    adc #>HR_WINDOW
    bcc mp_modulate
    jsr hard_restart

mp_modulate:
    jsr update_lead
    jsr update_chords
    jsr update_bass_pw
    jsr update_filter
    jsr update_energy
    rts

// ------------------------------------------------------------------------------
// rd = step + 1, wrapping at TOTAL_STEPS
// ------------------------------------------------------------------------------
calc_next_index:
    clc
    lda step_lo
    adc #1
    sta rd_lo
    lda step_hi
    adc #0
    sta rd_hi
    cmp #>TOTAL_STEPS
    bne cni_done
    lda rd_lo
    cmp #<TOTAL_STEPS
    bne cni_done
    lda #0
    sta rd_lo
    sta rd_hi
cni_done:
    rts

// ------------------------------------------------------------------------------
// Read one score row (index rd) from the four contiguous 320-byte sequences.
// 320 = 256 + 64, so each next table is one page up and 64 bytes further.
// ------------------------------------------------------------------------------
read_step_row:
    clc
    lda rd_lo
    adc #<v1_seq
    sta ZP_SEQ
    lda rd_hi
    adc #>v1_seq
    sta ZP_SEQ+1
    ldy #0
    lda (ZP_SEQ),y
    sta rd_v1
    inc ZP_SEQ+1
    ldy #64
    lda (ZP_SEQ),y
    sta rd_v2
    inc ZP_SEQ+1
    ldy #128
    lda (ZP_SEQ),y
    sta rd_v3
    inc ZP_SEQ+1
    ldy #192
    lda (ZP_SEQ),y
    sta rd_bass
    rts

// ------------------------------------------------------------------------------
// Hard restart: gate off with ADSR = 0 ahead of the next event on each voice
// ------------------------------------------------------------------------------
hard_restart:
    jsr calc_next_index
    jsr read_step_row

    lda rd_v1
    beq hr_chord                // hold: keep ringing
    cmp #$ff
    beq hr_chord                // note-off: let the natural release play
    lda #0
    sta v1_gate
    sta SID_V1_AD
    sta SID_V1_SR
    lda v1_wave
    sta SID_V1_CTRL
hr_chord:
    lda rd_v2
    beq hr_bass
    lda #0
    sta v2_gate
    sta SID_V2_AD
    sta SID_V2_SR
    lda #$40
    sta SID_V2_CTRL
hr_bass:
    lda rd_v3
    ora rd_bass
    beq hr_done
    lda #0
    sta v3_drum_active
    sta SID_V3_AD
    sta SID_V3_SR
    lda #$40
    sta SID_V3_CTRL
hr_done:
    rts

// ------------------------------------------------------------------------------
// Trigger all events of the current step
// ------------------------------------------------------------------------------
play_current_step:
    lda step_lo
    sta rd_lo
    lda step_hi
    sta rd_hi
    jsr read_step_row

    // ---- Voice 1: lead (0 = hold, $ff = note off)
    lda rd_v1
    beq lead_hold
    cmp #$ff
    beq lead_release
    sta v1_note
    tax
    lda sid_freq_lo,x
    sta v1_base_lo
    sta SID_V1_FREQ_LO
    lda sid_freq_hi,x
    sta v1_base_hi
    sta SID_V1_FREQ_HI
    lda vib_depth,x
    sta v1_vib_depth
    lda #0
    sta v1_vib_lo
    sta v1_vib_hi
    sta v1_vib_phase
    sta v1_frames
    lda #LEAD_AD
    sta SID_V1_AD
    lda #LEAD_SR
    sta SID_V1_SR
    lda #$20
    sta v1_wave
    lda #$01
    sta v1_gate
    lda #$21                    // sawtooth bite + gate
    sta SID_V1_CTRL
    lda #127
    sta v1_energy
    jmp lead_hold
lead_release:
    lda #0
    sta v1_gate
    sta v1_note
    lda v1_wave
    sta SID_V1_CTRL
lead_hold:

    // ---- Voice 2: chord (re-struck every hit)
    lda rd_v2
    beq chord_hold
    sta v2_chord
    lda #0
    sta v2_arp_phase
    lda #CHORD_AD
    sta SID_V2_AD
    lda #CHORD_SR
    sta SID_V2_SR
    lda #$41
    sta SID_V2_CTRL
    lda #1
    sta v2_gate
    lda #127
    sta v2_energy
    lda #FILTER_HIT
    sta filter_env
chord_hold:

    // ---- Voice 3: bass score + drum hits on the same channel
    lda rd_bass
    beq bass_same
    sta v3_bass_note
bass_same:
    ldx rd_v3
    beq v3_no_drum
    cpx #4
    bcs v3_no_drum
    jmp start_drum
v3_no_drum:
    lda rd_bass
    beq v3_done
    lda #0
    sta v3_drum_active
    jmp restore_bass
v3_done:
    rts

// ------------------------------------------------------------------------------
// Drums: X = 1 kick, 2 snare, 3 hat
// ------------------------------------------------------------------------------
start_drum:
    stx v3_drum_type
    lda drum_start-1,x
    sta v3_drum_pos
    lda drum_ad-1,x
    sta SID_V3_AD
    lda #$00
    sta SID_V3_SR
    sta SID_V3_FREQ_LO
    sta SID_V3_PW_LO
    lda #$08
    sta SID_V3_PW_HI
    lda #1
    sta v3_drum_active

    // Kick the spectrum where this drum lives
    lda drum_spec_lvl-1,x
    sta inj_arg
    lda drum_spec_col-1,x
    tax
    lda inj_arg
    jsr inject_peak

    lda v3_drum_type
    cmp #2
    bne sd_play
    lda #3
    sta border_flash            // snare: border flash
sd_play:
    jmp drum_frame

update_drum:
    lda v3_drum_active
    bne drum_frame
    rts

drum_frame:
    ldx v3_drum_pos
    lda drum_wave,x
    beq drum_end
    pha
    lda drum_freq,x
    sta SID_V3_FREQ_HI
    pla
    sta SID_V3_CTRL
    inc v3_drum_pos
    rts
drum_end:
    lda #0
    sta v3_drum_active
    // fall through: bring the bass back

restore_bass:
    ldx v3_bass_note
    beq rb_done
    lda sid_freq_lo,x
    sta SID_V3_FREQ_LO
    lda sid_freq_hi,x
    sta SID_V3_FREQ_HI
    lda #BASS_AD
    sta SID_V3_AD
    lda #BASS_SR
    sta SID_V3_SR
    lda #$41
    sta SID_V3_CTRL
rb_done:
    rts

// ------------------------------------------------------------------------------
// Lead: pulse-width sweep, saw->pulse wavetable, pitch-scaled vibrato
// ------------------------------------------------------------------------------
update_lead:
    lda v1_pw_dir
    bne pw1_down
    clc
    lda v1_pw_lo
    adc #$30
    sta v1_pw_lo
    lda v1_pw_hi
    adc #$00
    sta v1_pw_hi
    cmp #$0c
    bcc pw1_store
    lda #1
    sta v1_pw_dir
    jmp pw1_store
pw1_down:
    sec
    lda v1_pw_lo
    sbc #$30
    sta v1_pw_lo
    lda v1_pw_hi
    sbc #$00
    sta v1_pw_hi
    cmp #$04
    bcs pw1_store
    lda #0
    sta v1_pw_dir
pw1_store:
    lda v1_pw_lo
    sta SID_V1_PW_LO
    lda v1_pw_hi
    sta SID_V1_PW_HI

    lda v1_note
    beq lead_done

    lda v1_frames
    cmp #$f0
    bcs lead_frames_ok
    inc v1_frames
lead_frames_ok:
    lda v1_frames
    cmp #3
    bcc lead_saw
    lda #$40                    // pulse body
    jmp lead_set_wave
lead_saw:
    lda #$20                    // sawtooth attack
lead_set_wave:
    sta v1_wave
    ora v1_gate
    sta SID_V1_CTRL

    lda v1_frames
    cmp #VIB_DELAY
    bcc lead_done
    inc v1_vib_phase
    lda v1_vib_phase
    and #$07
    tax
    lda vib_dir,x
    bne vib_down
    clc
    lda v1_vib_lo
    adc v1_vib_depth
    sta v1_vib_lo
    lda v1_vib_hi
    adc #0
    sta v1_vib_hi
    jmp vib_apply
vib_down:
    sec
    lda v1_vib_lo
    sbc v1_vib_depth
    sta v1_vib_lo
    lda v1_vib_hi
    sbc #0
    sta v1_vib_hi
vib_apply:
    clc
    lda v1_base_lo
    adc v1_vib_lo
    sta SID_V1_FREQ_LO
    lda v1_base_hi
    adc v1_vib_hi
    sta SID_V1_FREQ_HI
lead_done:
    rts

// Triangle: +,+,-,-,-,-,+,+  -> offsets d,2d,d,0,-d,-2d,-d,0
vib_dir:
    .byte 0, 0, 0, 1, 1, 1, 1, 0

// ------------------------------------------------------------------------------
// Chords: PWM sweep + 50Hz triad arpeggio
// ------------------------------------------------------------------------------
update_chords:
    inc v2_pwm_idx
    lda v2_pwm_idx
    and #$3f
    tax
    lda pwm_table_lo,x
    sta SID_V2_PW_LO
    lda pwm_table_hi,x
    sta SID_V2_PW_HI

    ldy v2_chord
    beq chords_done
    lda chord_offset,y
    clc
    adc v2_arp_phase
    tax
    lda chord_triads,x
    sta v2_cur_note
    tax
    lda sid_freq_lo,x
    sta SID_V2_FREQ_LO
    lda sid_freq_hi,x
    sta SID_V2_FREQ_HI
    ldx v2_arp_phase
    inx
    cpx #3
    bcc arp_store
    ldx #0
arp_store:
    stx v2_arp_phase
chords_done:
    rts

chord_offset:
    .byte 0, 0, 3, 6, 9, 12, 15, 18

chord_triads:
    .byte 37, 41, 44    // Db
    .byte 39, 42, 46    // Ebm
    .byte 44, 49, 51    // Absus4
    .byte 44, 48, 51    // Ab
    .byte 42, 46, 49    // Gb
    .byte 41, 44, 48    // Fm
    .byte 34, 37, 41    // Bbm

// ------------------------------------------------------------------------------
// Bass: slow pulse-width drift (only while no drum owns the voice)
// ------------------------------------------------------------------------------
update_bass_pw:
    lda v3_drum_active
    bne bpw_done
    lda v2_pwm_idx
    clc
    adc #32
    lsr
    and #$3f
    tax
    lda pwm_table_lo,x
    sta SID_V3_PW_LO
    lda pwm_table_hi,x
    sta SID_V3_PW_HI
bpw_done:
    rts

// ------------------------------------------------------------------------------
// Filter: slow LFO sweep + decaying envelope on every chord hit
// ------------------------------------------------------------------------------
update_filter:
    inc filter_lfo
    lda filter_lfo
    lsr
    tax
    lda filter_table,x
    clc
    adc filter_env
    bcc flt_store
    lda #$ff
flt_store:
    sta SID_FLT_HI
    sta filter_cutoff
    lda filter_env
    sec
    sbc #3
    bcs flt_env_store
    lda #0
flt_env_store:
    sta filter_env
    rts

// ------------------------------------------------------------------------------
// Envelope models for the meters (0..127). Voice 3 reads the real ENV3.
// ------------------------------------------------------------------------------
update_energy:
    lda v1_gate
    beq e1_release
    lda v1_energy
    cmp #96
    bcc e1_done
    sbc #2
    sta v1_energy
    jmp e1_done
e1_release:
    lda v1_energy
    sec
    sbc #5
    bcs e1_store
    lda #0
e1_store:
    sta v1_energy
e1_done:
    lda v2_gate
    beq e2_release
    lda v2_energy
    cmp #56
    bcc e2_done
    sbc #5
    sta v2_energy
    jmp e2_done
e2_release:
    lda v2_energy
    sec
    sbc #12
    bcs e2_store
    lda #0
e2_store:
    sta v2_energy
e2_done:
    lda SID_ENV3
    lsr
    sta v3_energy
    rts

// ==============================================================================
// VISUALS
// ==============================================================================
update_visuals:
    jsr update_border
    jsr update_header
    jsr update_position
    jsr update_channels
    jsr update_spectrum
    rts

update_border:
    ldx border_flash
    lda flash_colors,x
    sta VIC_BORDER
    txa
    beq ub_done
    dec border_flash
ub_done:
    rts

// ------------------------------------------------------------------------------
// Rainbow bands (rows 0 and 3, opposite directions) + title light sweep
// ------------------------------------------------------------------------------
update_header:
    inc anim_frame
    lda anim_frame
    lsr
    and #$0f
    sta band_phase
    tay
    ldx #0
uh_band0:
    lda band_colors,y
    sta COLOR_RAM + 0*40,x
    iny
    inx
    cpx #40
    bne uh_band0

    lda #16
    sec
    sbc band_phase
    tay
    ldx #0
uh_band3:
    lda band_colors,y
    sta COLOR_RAM + 3*40,x
    iny
    inx
    cpx #40
    bne uh_band3

    lda anim_frame
    lsr
    and #$3f
    eor #$3f
    tay
    ldx #0
uh_title:
    lda shine_strip,y
    sta COLOR_RAM + 1*40,x
    iny
    inx
    cpx #40
    bne uh_title
    rts

// ------------------------------------------------------------------------------
// Section name, score bar number, beat dots, song progress line
// ------------------------------------------------------------------------------
update_position:
    lda step_lo
    lsr
    lsr
    lsr
    lsr
    ldx step_hi
    beq up_bar_ok
    clc
    adc #16
up_bar_ok:
    sta cur_bar

    tax
    lda bar_section,x
    cmp shown_section
    beq up_sec_same
    sta shown_section
    tax
    lda section_name_off,x
    tax
    ldy #0
up_sec_loop:
    lda section_names,x
    sta SCREEN_RAM + 5*40 + 1,y
    inx
    iny
    cpy #10
    bne up_sec_loop
up_sec_same:

    ldx cur_bar
    lda score_bar_tens,x
    sta SCREEN_RAM + 5*40 + 17
    lda score_bar_ones,x
    sta SCREEN_RAM + 5*40 + 18

    lda step_lo
    lsr
    lsr
    and #$03
    sta cur_beat
    ldx #3
up_beat_loop:
    ldy beat_col,x
    cpx cur_beat
    bne up_beat_dim
    lda #$51                    // filled circle
    sta SCREEN_RAM + 5*40,y
    lda beat_lit,x
    sta COLOR_RAM + 5*40,y
    jmp up_beat_next
up_beat_dim:
    lda #$57                    // hollow circle
    sta SCREEN_RAM + 5*40,y
    lda #$0b
    sta COLOR_RAM + 5*40,y
up_beat_next:
    dex
    bpl up_beat_loop

    // progress = bar*2 + half-bar (0..39)
    lda cur_bar
    asl
    sta prog_tmp
    lda step_lo
    and #$08
    beq up_prog_half
    inc prog_tmp
up_prog_half:
    lda prog_tmp
    cmp shown_progress
    beq up_done
    sta shown_progress
    ldx #39
up_prog_loop:
    cpx shown_progress
    beq up_prog_head
    bcc up_prog_past
    lda #$40
    sta SCREEN_RAM + 6*40,x
    lda #$0b
    sta COLOR_RAM + 6*40,x
    jmp up_prog_next
up_prog_past:
    lda #$40
    sta SCREEN_RAM + 6*40,x
    lda #$0e
    sta COLOR_RAM + 6*40,x
    jmp up_prog_next
up_prog_head:
    lda #$51
    sta SCREEN_RAM + 6*40,x
    lda #$01
    sta COLOR_RAM + 6*40,x
up_prog_next:
    dex
    bpl up_prog_loop
up_done:
    rts

// ------------------------------------------------------------------------------
// Channel strip: names, VU bars, label lighting
// ------------------------------------------------------------------------------
update_channels:
    // ---- lead (row 8)
    ldx v1_note
    bne uc_lead_name
    lda #$2d
    sta SCREEN_RAM + 8*40 + NAME_X
    sta SCREEN_RAM + 8*40 + NAME_X + 1
    sta SCREEN_RAM + 8*40 + NAME_X + 2
    jmp uc_lead_bar
uc_lead_name:
    PutNote(8)
uc_lead_bar:
    lda v1_energy
    ldy #8
    jsr draw_hbar
    lda v1_energy
    lsr
    lsr
    lsr
    lsr
    tax
    lda ramp_lead,x
    PaintStrip(8)

    // ---- chords (row 9)
    lda v2_chord
    asl
    asl
    tax
    lda chord_names,x
    sta SCREEN_RAM + 9*40 + NAME_X
    lda chord_names+1,x
    sta SCREEN_RAM + 9*40 + NAME_X + 1
    lda chord_names+2,x
    sta SCREEN_RAM + 9*40 + NAME_X + 2
    lda chord_names+3,x
    sta SCREEN_RAM + 9*40 + NAME_X + 3
    lda v2_energy
    ldy #9
    jsr draw_hbar
    lda v2_energy
    lsr
    lsr
    lsr
    lsr
    tax
    lda ramp_chord,x
    PaintStrip(9)

    // ---- bass / drums (row 10)
    lda v3_drum_active
    beq uc_bass_name
    lda v3_drum_type
    asl
    asl
    tax
    lda drum_names-4,x
    sta SCREEN_RAM + 10*40 + NAME_X
    lda drum_names-3,x
    sta SCREEN_RAM + 10*40 + NAME_X + 1
    lda drum_names-2,x
    sta SCREEN_RAM + 10*40 + NAME_X + 2
    lda drum_names-1,x
    sta SCREEN_RAM + 10*40 + NAME_X + 3
    jmp uc_bass_bar
uc_bass_name:
    ldx v3_bass_note
    PutNote(10)
    lda #$20
    sta SCREEN_RAM + 10*40 + NAME_X + 3
uc_bass_bar:
    lda v3_energy
    ldy #10
    jsr draw_hbar
    lda v3_energy
    lsr
    lsr
    lsr
    lsr
    tax
    lda ramp_bass,x
    PaintStrip(10)

    // ---- filter (row 11): "$xx" cutoff + bar
    lda #$24
    sta SCREEN_RAM + 11*40 + NAME_X
    lda filter_cutoff
    lsr
    lsr
    lsr
    lsr
    tax
    lda hex_digits,x
    sta SCREEN_RAM + 11*40 + NAME_X + 1
    lda filter_cutoff
    and #$0f
    tax
    lda hex_digits,x
    sta SCREEN_RAM + 11*40 + NAME_X + 2
    lda filter_cutoff
    lsr
    ldy #11
    jmp draw_hbar

// A = level 0..127, Y = screen row. 16 cells with 1/8-cell resolution.
draw_hbar:
    sta hb_level
    lda row_lo,y
    clc
    adc #VU_X
    sta ZP_PTR
    lda row_hi,y
    adc #0
    sta ZP_PTR+1
    lda hb_level
    lsr
    lsr
    lsr
    sta hb_full
    ldy #0
hb_full_loop:
    cpy hb_full
    beq hb_partial
    lda #$a0
    sta (ZP_PTR),y
    iny
    bne hb_full_loop
hb_partial:
    lda hb_level
    and #$07
    tax
    lda hbar_chars,x
    sta (ZP_PTR),y
    iny
    lda #$20
hb_clear:
    cpy #16
    bcs hb_done
    sta (ZP_PTR),y
    iny
    bne hb_clear
hb_done:
    rts

// ------------------------------------------------------------------------------
// Pitch spectrum: gravity, inject each voice at its pitch, draw with mirror
// ------------------------------------------------------------------------------
update_spectrum:
    ldx #SPEC_COLS-1
us_decay:
    lda spec_h,x
    sec
    sbc #2
    bcs us_decay_store
    lda #0
us_decay_store:
    sta spec_h,x
    dex
    bpl us_decay

    ldx v1_note
    beq us_chord
    lda note_col,x
    tax
    lda v1_energy
    lsr
    jsr inject_peak
us_chord:
    ldx v2_chord
    beq us_bass
    ldx v2_cur_note
    lda note_col,x
    tax
    lda v2_energy
    lsr
    jsr inject_peak
us_bass:
    lda v3_drum_active
    bne us_draw
    ldx v3_bass_note
    beq us_draw
    lda note_col,x
    tax
    lda v3_energy
    lsr
    jsr inject_peak

us_draw:
    ldx #SPEC_COLS-1
us_col:
    ldy spec_h,x
    .for (var r=0; r<8; r++) {
        lda spec_lut + r*65,y
        sta SCREEN_RAM + (SPEC_BOTTOM-r)*40 + SPEC_X,x
    }
    .for (var r=0; r<2; r++) {
        lda refl_lut + r*65,y
        sta SCREEN_RAM + (SPEC_BOTTOM+1+r)*40 + SPEC_X,x
    }
    dex
    bpl us_col
    rts

// A = level (0..64), X = centre column. Raises a 5-column peak.
inject_peak:
    sta inj_level
    txa
    sec
    sbc #2
    sta inj_col
    ldy #0
ip_loop:
    ldx inj_col
    cpx #SPEC_COLS
    bcs ip_next
    lda inj_level
    sec
    sbc spec_falloff,y
    bcc ip_next
    cmp spec_h,x
    bcc ip_next
    sta spec_h,x
ip_next:
    inc inj_col
    iny
    cpy #5
    bne ip_loop
    rts

spec_falloff:
    .byte 24, 10, 0, 10, 24

// ------------------------------------------------------------------------------
// Smooth scroller (row 24)
// ------------------------------------------------------------------------------
update_scroller:
    lda scroll_x
    sec
    sbc #SCROLL_SPEED
    bpl sc_store
    and #$07
    sta scroll_x
    ldx #0
sc_shift:
    lda SCREEN_RAM + SCROLL_ROW*40 + 1,x
    sta SCREEN_RAM + SCROLL_ROW*40,x
    inx
    cpx #39
    bne sc_shift
sc_fetch:
    lda scroll_text             // operand is self-modified
    bne sc_put
    lda #<scroll_text
    sta sc_fetch+1
    lda #>scroll_text
    sta sc_fetch+2
    jmp sc_fetch
sc_put:
    sta SCREEN_RAM + SCROLL_ROW*40 + 39
    inc sc_fetch+1
    bne sc_done
    inc sc_fetch+2
sc_done:
    rts
sc_store:
    sta scroll_x
    rts

// ==============================================================================
// STATIC SCREEN
// ==============================================================================
build_screen:
    ldx #39
bs_rows:
    lda #$62                    // lower half block
    sta SCREEN_RAM + 0*40,x
    lda #$e2                    // upper half block
    sta SCREEN_RAM + 3*40,x
    dex
    bpl bs_rows

    ldx #15
bs_vu:
    lda vu_gradient,x
    sta COLOR_RAM + 8*40 + VU_X,x
    sta COLOR_RAM + 9*40 + VU_X,x
    sta COLOR_RAM + 10*40 + VU_X,x
    lda filter_gradient,x
    sta COLOR_RAM + 11*40 + VU_X,x
    dex
    bpl bs_vu

    ldx #SPEC_COLS-1
bs_spec:
    .for (var r=0; r<8; r++) {
        lda #specColors.get(r)
        sta COLOR_RAM + (SPEC_BOTTOM-r)*40 + SPEC_X,x
    }
    lda #$06
    sta COLOR_RAM + (SPEC_BOTTOM+1)*40 + SPEC_X,x
    lda #$0b
    sta COLOR_RAM + (SPEC_BOTTOM+2)*40 + SPEC_X,x
    dex
    bpl bs_spec

    ldx #39
bs_scroll:
    lda scroll_fade,x
    sta COLOR_RAM + SCROLL_ROW*40,x
    dex
    bpl bs_scroll

    lda #$03
    PaintStrip(11)

    jmp draw_static_text

// List format: row, column, colour, text..., 0   |   $ff ends the list
draw_static_text:
    lda #<static_text
    sta ZP_SRC
    lda #>static_text
    sta ZP_SRC+1
dst_entry:
    ldy #0
    lda (ZP_SRC),y
    cmp #$ff
    beq dst_done
    tax
    iny
    lda (ZP_SRC),y
    clc
    adc row_lo,x
    sta ZP_PTR
    sta ZP_COL
    lda row_hi,x
    adc #0
    sta ZP_PTR+1
    clc
    adc #>(COLOR_RAM - SCREEN_RAM)
    sta ZP_COL+1
    iny
    lda (ZP_SRC),y
    sta dst_color
    clc
    lda ZP_SRC
    adc #3
    sta ZP_SRC
    bcc dst_text
    inc ZP_SRC+1
dst_text:
    ldy #0
dst_char:
    lda (ZP_SRC),y
    beq dst_end
    sta (ZP_PTR),y
    lda dst_color
    sta (ZP_COL),y
    iny
    bne dst_char
dst_end:
    iny
    tya
    clc
    adc ZP_SRC
    sta ZP_SRC
    bcc dst_entry
    inc ZP_SRC+1
    jmp dst_entry
dst_done:
    rts

static_text:
    .byte 1, 6, $0e
    .text "VIDEO KILLED THE RADIO STAR"
    .byte 0
    .byte 2, 1, $0f
    .text "THE BUGGLES (1979)  *  SID BY ASTENG88"
    .byte 0
    .byte 5, 1, $07
    .text "          "
    .byte 0
    .byte 5, 13, $0c
    .text "BAR"
    .byte 0
    .byte 5, 17, $01
    .text "  "
    .byte 0
    .byte 5, 21, $0c
    .text "131 BPM"
    .byte 0
    .byte 8, 1, $0b
    .text "LEAD"
    .byte 0
    .byte 8, 29, $0b
    .text "SAW>PULSE"
    .byte 0
    .byte 9, 1, $0b
    .text "CHRD"
    .byte 0
    .byte 9, 29, $0b
    .text "ARP + PWM"
    .byte 0
    .byte 10, 1, $0b
    .text "BASS"
    .byte 0
    .byte 10, 29, $0b
    .text "BASS+DRUMS"
    .byte 0
    .byte 11, 1, $03
    .text "FILT"
    .byte 0
    .byte 11, 29, $03
    .text "LOWPASS V2"
    .byte 0
    .byte 20, 1, $0b
    .text "LO"
    .byte 0
    .byte 20, 37, $0b
    .text "HI"
    .byte 0
    .byte $ff

scroll_text:
    .text "     VIDEO KILLED THE RADIO STAR  -  A THREE-VOICE SID COVER FOR THE COMMODORE 64 ULTIMATE     "
    .text "VOICE 1: SAWTOOTH ATTACK MORPHING INTO A SWEEPING PULSE LEAD WITH DELAYED, PITCH-SCALED VIBRATO     "
    .text "VOICE 2: 50HZ TRIAD ARPEGGIOS THROUGH THE RESONANT LOW-PASS FILTER, RE-STRUCK ON EVERY CHORD     "
    .text "VOICE 3: PULSE BASS SHARING ITS CHANNEL WITH WAVETABLE KICK, SNARE AND HI-HAT     "
    .text "HARD-RESTART ENVELOPES KEEP EVERY NOTE CRISP     DEMO BY ASTENG88          "
    .byte 0

// ==============================================================================
// DISPLAY TABLES
// ==============================================================================
section_names:
    .text "VERSE     "
    .text "RESPONSE  "
    .text "BUILD-UP  "
    .text "CHORUS    "
    .text "TURNAROUND"
section_name_off:
    .byte 0, 10, 20, 30, 40
// Arrangement bars 0..19 = score bars 10-17, 24-35
bar_section:
    .byte 0,0,0,0,0,0,1,1,2,2,2,2,3,3,3,3,3,3,4,4
score_bar_tens:
    .byte $31,$31,$31,$31,$31,$31,$31,$31,$32,$32,$32,$32,$32,$32,$33,$33,$33,$33,$33,$33
score_bar_ones:
    .byte $30,$31,$32,$33,$34,$35,$36,$37,$34,$35,$36,$37,$38,$39,$30,$31,$32,$33,$34,$35

beat_col:
    .byte 31, 33, 35, 37
beat_lit:
    .byte $07, $01, $01, $01

chord_names:
    .text "----"
    .text "DB  "
    .text "EBM "
    .text "ABS4"
    .text "AB  "
    .text "GB  "
    .text "FM  "
    .text "BBM "
drum_names:
    .text "KICK"
    .text "SNRE"
    .text "HAT "
hex_digits:
    .text "0123456789ABCDEF"

hbar_chars:
    .byte $20, $65, $74, $75, $61, $f6, $ea, $e7

vu_gradient:
    .byte $05,$05,$05,$05,$05,$0d,$0d,$0d,$0d,$07,$07,$07,$08,$08,$02,$02
filter_gradient:
    .byte $06,$06,$06,$04,$04,$0e,$0e,$0e,$03,$03,$03,$0d,$0d,$01,$01,$01

ramp_lead:
    .byte $0b,$0b,$0c,$08,$08,$07,$07,$01
ramp_chord:
    .byte $0b,$0b,$0c,$06,$0e,$0e,$03,$01
ramp_bass:
    .byte $0b,$0b,$0c,$09,$02,$0a,$0a,$01

flash_colors:
    .byte $00, $0b, $06, $0e

band_colors:
.for (var i=0; i<64; i++) {
    .byte bandList.get(i & 15)
}

shine_strip:
.for (var i=0; i<104; i++) {
    .if (i >= 50 && i < 55) {
        .byte shineCols.get(i-50)
    } else {
        .byte $0e
    }
}

scroll_fade:
.for (var i=0; i<40; i++) {
    .var d = min(i, 39-i)
    .byte d < 6 ? fadeCols.get(d) : $01
}

row_lo:
.for (var r=0; r<25; r++) {
    .byte <(SCREEN_RAM + r*40)
}
row_hi:
.for (var r=0; r<25; r++) {
    .byte >(SCREEN_RAM + r*40)
}

// Spectrum bar characters: [row][height 0..64]
spec_lut:
.for (var r=0; r<8; r++) {
    .for (var h=0; h<65; h++) {
        .byte upChars.get(max(0, min(8, h - r*8)))
    }
}
refl_lut:
.for (var r=0; r<2; r++) {
    .for (var h=0; h<65; h++) {
        .byte dnChars.get(max(0, min(8, h - r*8)))
    }
}

// Note index -> spectrum column (notes 22..64 span the 32 bands)
note_col:
.for (var i=0; i<96; i++) {
    .byte max(0, min(SPEC_COLS-1, floor((i-22)*SPEC_COLS/42)))
}

note_c1:
.for (var i=0; i<96; i++) {
    .byte nnA.get(i - 12*floor(i/12))
}
note_c2:
.for (var i=0; i<96; i++) {
    .byte nnB.get(i - 12*floor(i/12))
}
note_oct:
.for (var i=0; i<96; i++) {
    .byte $30 + floor(i/12)
}

// ==============================================================================
// SOUND TABLES
// ==============================================================================
sid_freq_lo:
    .fill 96, <sidPitch(i)
sid_freq_hi:
    .fill 96, >sidPitch(i)

// Vibrato step = 1/8 semitone at each pitch (peak swing = 1/4 semitone)
vib_depth:
.for (var i=0; i<96; i++) {
    .byte min(255, floor((sidPitch(i+1) - sidPitch(i)) / 8))
}

// Drums: per-frame waveform + frequency-high, 0 = end -> bass returns
drum_start:
    .byte 0, 7, 14
drum_ad:
    .byte $08, $09, $02
drum_spec_col:
    .byte 1, 16, 29
drum_spec_lvl:
    .byte 64, 52, 40
drum_wave:
    .byte $81,$41,$41,$41,$41,$40,$00       // kick: noise click, falling pulse
    .byte $81,$41,$81,$81,$81,$80,$00       // snare: crack, body, noise tail
    .byte $81,$81,$80,$00                   // closed hat
drum_freq:
    .byte $1c,$0b,$08,$06,$04,$03,$00
    .byte $24,$0e,$1c,$18,$14,$12,$00
    .byte $68,$60,$58,$00

// 64-step PWM sine ($0308 to $0DF8)
pwm_table_lo:
    .byte $80, $8c, $97, $a3, $ae, $b9, $c3, $cc, $d5, $dd, $e4, $ea, $ef, $f3, $f6, $f7
    .byte $f8, $f7, $f6, $f3, $ef, $ea, $e4, $dd, $d5, $cc, $c3, $b9, $ae, $a3, $97, $8c
    .byte $80, $74, $69, $5d, $52, $47, $3d, $34, $2b, $23, $1c, $16, $11, $0d, $0a, $09
    .byte $08, $09, $0a, $0d, $11, $16, $1c, $23, $2b, $34, $3d, $47, $52, $5d, $69, $74
pwm_table_hi:
    .byte $08, $08, $09, $09, $0a, $0a, $0b, $0b, $0c, $0c, $0c, $0c, $0d, $0d, $0d, $0d
    .byte $0d, $0d, $0d, $0d, $0d, $0c, $0c, $0c, $0c, $0b, $0b, $0a, $0a, $09, $09, $08
    .byte $08, $08, $07, $07, $06, $06, $05, $05, $04, $04, $04, $04, $03, $03, $03, $03
    .byte $03, $03, $03, $03, $03, $04, $04, $04, $04, $05, $05, $06, $06, $07, $07, $08

// 128-step filter sweep ($28 to $78)
filter_table:
    .byte $50, $52, $54, $56, $58, $5a, $5c, $5d, $5f, $61, $63, $65, $66, $68, $69, $6b
    .byte $6c, $6e, $6f, $70, $71, $72, $73, $74, $75, $76, $76, $77, $77, $78, $78, $78
    .byte $78, $78, $78, $78, $77, $77, $76, $76, $75, $74, $73, $72, $71, $70, $6f, $6e
    .byte $6c, $6b, $69, $68, $66, $65, $63, $61, $5f, $5d, $5c, $5a, $58, $56, $54, $52
    .byte $50, $4e, $4c, $4a, $48, $46, $44, $43, $41, $3f, $3d, $3b, $3a, $38, $37, $35
    .byte $34, $32, $31, $30, $2f, $2e, $2d, $2c, $2b, $2a, $2a, $29, $29, $28, $28, $28
    .byte $28, $28, $28, $28, $29, $29, $2a, $2a, $2b, $2c, $2d, $2e, $2f, $30, $31, $32
    .byte $34, $35, $37, $38, $3a, $3b, $3d, $3f, $41, $43, $44, $46, $48, $4a, $4c, $4e

// ==============================================================================
// VARIABLES
// ==============================================================================
tempo_lo:           .byte 0
tempo_hi:           .byte 0
step_lo:            .byte 0
step_hi:            .byte 0
rd_lo:              .byte 0
rd_hi:              .byte 0
rd_v1:              .byte 0
rd_v2:              .byte 0
rd_v3:              .byte 0
rd_bass:            .byte 0

v1_note:            .byte 0
v1_base_lo:         .byte 0
v1_base_hi:         .byte 0
v1_vib_lo:          .byte 0
v1_vib_hi:          .byte 0
v1_vib_depth:       .byte 0
v1_vib_phase:       .byte 0
v1_frames:          .byte 0
v1_wave:            .byte $20
v1_gate:            .byte 0
v1_energy:          .byte 0
v1_pw_lo:           .byte $00
v1_pw_hi:           .byte $08
v1_pw_dir:          .byte 0

v2_chord:           .byte 0
v2_arp_phase:       .byte 0
v2_cur_note:        .byte 0
v2_gate:            .byte 0
v2_energy:          .byte 0
v2_pwm_idx:         .byte 0

v3_bass_note:       .byte 0
v3_drum_active:     .byte 0
v3_drum_type:       .byte 0
v3_drum_pos:        .byte 0
v3_energy:          .byte 0

filter_lfo:         .byte 0
filter_env:         .byte 0
filter_cutoff:      .byte $50

border_flash:       .byte 0
anim_frame:         .byte 0
band_phase:         .byte 0
scroll_x:           .byte 7

cur_bar:            .byte 0
cur_beat:           .byte 0
shown_section:      .byte $ff
shown_progress:     .byte $ff
prog_tmp:           .byte 0

hb_level:           .byte 0
hb_full:            .byte 0
inj_level:          .byte 0
inj_col:            .byte 0
inj_arg:            .byte 0
dst_color:          .byte 0

spec_h:             .fill SPEC_COLS, 0

// ==============================================================================
// Score-derived compact arrangement: measures 10-17 and 24-35.
// Lead follows the piano melody, one octave lower; bar 17 is a lead rest.
// Bars 28-31 follow the descending line within the piano chord voicings.
// 0 = HOLD (not rest), $ff = gate off. Tied notes do not retrigger.
// Harmony is reduced to SID triads. Bass follows the piano reduction.
// Percussion is a new arrangement, not transcribed from the piano score.
// See radio-star-score-notes.csv for the source measure of every lead event.
// The four tables MUST stay contiguous (read_step_row relies on it).
// ==============================================================================
v1_seq:
    .byte $ff, $00, $31, $00, $31, $00, $33, $00, $33, $00, $31, $00, $31, $00, $33, $00 // Score 10
    .byte $33, $00, $31, $00, $31, $00, $33, $00, $33, $00, $00, $00, $ff, $00, $00, $00 // Score 11
    .byte $ff, $00, $31, $00, $31, $00, $33, $00, $33, $00, $31, $00, $31, $00, $33, $00 // Score 12
    .byte $33, $00, $31, $00, $31, $33, $00, $00, $33, $00, $00, $00, $00, $00, $00, $00 // Score 13
    .byte $ff, $00, $31, $00, $31, $00, $30, $00, $30, $00, $2e, $00, $2e, $2e, $00, $2e // Score 14
    .byte $00, $00, $2c, $00, $2c, $00, $2e, $00, $2c, $00, $00, $00, $00, $00, $00, $00 // Score 15
    .byte $38, $00, $00, $00, $3d, $00, $3a, $00, $00, $00, $00, $00, $00, $00, $00, $00 // Score 16
    .byte $ff, $00, $00, $00, $00, $00, $00, $00, $00, $00, $00, $00, $00, $00, $00, $00 // Score 17
    .byte $38, $00, $00, $00, $3d, $00, $3a, $00, $00, $00, $31, $00, $2e, $00, $2a, $00 // Score 24
    .byte $2c, $00, $31, $00, $33, $00, $31, $00, $35, $00, $00, $00, $33, $00, $31, $00 // Score 25
    .byte $38, $00, $00, $00, $3d, $00, $3a, $00, $00, $00, $31, $00, $2e, $00, $2a, $00 // Score 26
    .byte $2c, $00, $31, $00, $33, $00, $31, $00, $35, $00, $00, $00, $33, $00, $31, $00 // Score 27
    .byte $35, $00, $36, $00, $35, $00, $33, $00, $31, $00, $30, $00, $2e, $00, $2c, $00 // Score 28
    .byte $00, $00, $2e, $00, $2a, $00, $00, $00, $2a, $00, $2c, $00, $2e, $30, $31, $33 // Score 29
    .byte $35, $00, $36, $00, $35, $00, $33, $00, $31, $00, $30, $00, $2e, $00, $2c, $00 // Score 30
    .byte $00, $00, $2e, $00, $2a, $00, $00, $00, $2a, $00, $2c, $00, $2e, $30, $31, $33 // Score 31
    .byte $35, $00, $35, $00, $00, $00, $33, $00, $00, $00, $00, $00, $33, $00, $35, $00 // Score 32
    .byte $00, $00, $31, $00, $00, $00, $31, $00, $00, $00, $00, $00, $00, $00, $00, $00 // Score 33
    .byte $31, $00, $00, $00, $00, $00, $2e, $00, $31, $00, $35, $00, $00, $00, $31, $00 // Score 34
    .byte $00, $00, $2e, $00, $00, $00, $25, $00, $29, $00, $29, $00, $00, $00, $00, $00 // Score 35

v2_seq:
    .byte $01, $00, $01, $00, $01, $00, $02, $00, $02, $00, $02, $00, $02, $00, $03, $00 // Score 10
    .byte $03, $00, $03, $00, $03, $00, $03, $00, $04, $00, $04, $00, $04, $00, $04, $00 // Score 11
    .byte $01, $00, $01, $00, $01, $00, $02, $00, $02, $00, $02, $00, $02, $00, $03, $00 // Score 12
    .byte $03, $00, $03, $00, $03, $00, $03, $00, $04, $00, $04, $00, $04, $00, $04, $00 // Score 13
    .byte $01, $00, $01, $00, $01, $00, $02, $00, $02, $00, $02, $00, $02, $00, $03, $00 // Score 14
    .byte $03, $00, $03, $00, $03, $00, $03, $00, $04, $00, $04, $00, $04, $00, $04, $00 // Score 15
    .byte $01, $00, $01, $00, $01, $00, $02, $00, $02, $00, $02, $00, $02, $00, $03, $00 // Score 16
    .byte $03, $00, $03, $00, $03, $00, $03, $00, $04, $00, $04, $00, $04, $00, $04, $00 // Score 17
    .byte $01, $00, $01, $00, $01, $00, $01, $00, $05, $00, $05, $00, $05, $00, $05, $00 // Score 24
    .byte $01, $00, $01, $00, $01, $00, $01, $00, $06, $00, $06, $00, $05, $00, $05, $00 // Score 25
    .byte $01, $00, $01, $00, $01, $00, $01, $00, $05, $00, $05, $00, $05, $00, $05, $00 // Score 26
    .byte $01, $00, $01, $00, $01, $00, $01, $00, $06, $00, $06, $00, $04, $00, $04, $00 // Score 27
    .byte $01, $00, $01, $00, $01, $00, $01, $00, $01, $00, $01, $00, $01, $00, $01, $00 // Score 28
    .byte $05, $00, $05, $00, $05, $00, $05, $00, $05, $00, $05, $00, $05, $00, $05, $00 // Score 29
    .byte $01, $00, $01, $00, $01, $00, $01, $00, $01, $00, $01, $00, $01, $00, $01, $00 // Score 30
    .byte $05, $00, $05, $00, $05, $00, $05, $00, $05, $00, $05, $00, $05, $00, $05, $00 // Score 31
    .byte $01, $00, $01, $00, $01, $00, $01, $00, $04, $00, $04, $00, $04, $00, $04, $00 // Score 32
    .byte $07, $00, $07, $00, $07, $00, $07, $00, $06, $00, $06, $00, $06, $00, $06, $00 // Score 33
    .byte $03, $00, $03, $00, $03, $00, $03, $00, $03, $00, $03, $00, $03, $00, $03, $00 // Score 34
    .byte $07, $00, $07, $00, $07, $00, $07, $00, $07, $00, $07, $00, $07, $00, $07, $00 // Score 35

v3_seq:
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $00, $00, $03, $00, $02, $00, $03, $00 // Score 10
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $00, $00, $03, $00, $02, $00, $03, $00 // Score 11
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $00, $00, $03, $00, $02, $00, $03, $00 // Score 12
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $00, $00, $03, $00, $02, $00, $03, $00 // Score 13
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $00, $00, $03, $00, $02, $00, $03, $00 // Score 14
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $00, $00, $03, $00, $02, $00, $03, $00 // Score 15
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $00, $00, $03, $00, $02, $00, $03, $00 // Score 16
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $00, $00, $03, $00, $02, $03, $02, $03 // Score 17
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $01, $00, $03, $00, $02, $00, $03, $00 // Score 24
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $01, $00, $03, $00, $02, $00, $03, $00 // Score 25
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $01, $00, $03, $00, $02, $00, $03, $00 // Score 26
    .byte $01, $00, $03, $00, $02, $00, $03, $00, $01, $00, $03, $00, $02, $03, $02, $03 // Score 27
    .byte $01, $00, $03, $00, $02, $00, $03, $03, $01, $00, $03, $00, $02, $00, $03, $03 // Score 28
    .byte $01, $00, $03, $00, $02, $00, $03, $03, $01, $00, $03, $00, $02, $00, $03, $03 // Score 29
    .byte $01, $00, $03, $00, $02, $00, $03, $03, $01, $00, $03, $00, $02, $00, $03, $03 // Score 30
    .byte $01, $00, $03, $00, $02, $00, $03, $03, $01, $00, $03, $00, $02, $00, $03, $03 // Score 31
    .byte $01, $00, $03, $00, $02, $00, $03, $03, $01, $00, $03, $00, $02, $00, $03, $03 // Score 32
    .byte $01, $00, $03, $00, $02, $00, $03, $03, $01, $00, $03, $00, $02, $00, $03, $03 // Score 33
    .byte $01, $00, $03, $00, $02, $00, $03, $03, $01, $00, $03, $00, $02, $00, $03, $03 // Score 34
    .byte $01, $00, $03, $00, $02, $00, $03, $03, $01, $00, $03, $00, $02, $00, $03, $03 // Score 35

bass_seq:
    .byte $1d, $00, $1d, $00, $1d, $00, $1e, $00, $1e, $00, $1e, $00, $1e, $00, $20, $00 // Score 10
    .byte $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $1e, $00 // Score 11
    .byte $1d, $00, $1d, $00, $1d, $00, $1e, $00, $1e, $00, $1e, $00, $1e, $00, $20, $00 // Score 12
    .byte $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $1e, $00 // Score 13
    .byte $1d, $00, $1d, $00, $1d, $00, $1e, $00, $1e, $00, $1e, $00, $1e, $00, $20, $00 // Score 14
    .byte $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $1e, $00 // Score 15
    .byte $1d, $00, $1d, $00, $1d, $00, $1e, $00, $1e, $00, $1e, $00, $1e, $00, $20, $00 // Score 16
    .byte $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $20, $00, $1e, $00 // Score 17
    .byte $1d, $00, $25, $00, $29, $00, $1d, $00, $1e, $00, $25, $00, $2a, $00, $1e, $00 // Score 24
    .byte $20, $00, $25, $00, $2c, $00, $25, $00, $20, $00, $2c, $00, $1e, $00, $2a, $00 // Score 25
    .byte $1d, $00, $25, $00, $29, $00, $1d, $00, $1e, $00, $25, $00, $2a, $00, $1e, $00 // Score 26
    .byte $20, $00, $25, $00, $2c, $00, $25, $00, $20, $00, $27, $00, $20, $00, $27, $00 // Score 27
    .byte $19, $00, $19, $00, $25, $00, $19, $00, $19, $00, $19, $00, $25, $00, $19, $00 // Score 28
    .byte $1e, $00, $1e, $00, $2a, $00, $1e, $00, $1e, $00, $1e, $00, $2a, $00, $1e, $00 // Score 29
    .byte $19, $00, $19, $00, $25, $00, $19, $00, $19, $00, $19, $00, $25, $00, $19, $00 // Score 30
    .byte $1e, $00, $1e, $00, $2a, $00, $1e, $00, $1e, $00, $1e, $00, $2a, $00, $1e, $00 // Score 31
    .byte $19, $00, $20, $00, $25, $00, $20, $00, $18, $00, $20, $00, $24, $00, $20, $00 // Score 32
    .byte $16, $00, $1d, $00, $25, $00, $1d, $00, $24, $00, $1d, $00, $22, $00, $1d, $00 // Score 33
    .byte $20, $00, $20, $00, $2c, $00, $20, $00, $20, $00, $20, $00, $2c, $00, $20, $00 // Score 34
    .byte $22, $00, $22, $00, $2e, $00, $22, $00, $22, $00, $22, $00, $2e, $00, $22, $00 // Score 35

seq_end:
.assert "row reader assumes 320 steps", TOTAL_STEPS, 320
.assert "chord steps follow lead steps", v2_seq, v1_seq + TOTAL_STEPS
.assert "drum steps follow chord steps", v3_seq, v2_seq + TOTAL_STEPS
.assert "bass steps follow drum steps", bass_seq, v3_seq + TOTAL_STEPS
.assert "bass steps", seq_end - bass_seq, TOTAL_STEPS
