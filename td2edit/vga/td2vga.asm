; -----------------------------------------------------------------------
; Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
; -----------------------------------------------------------------------
; =============================================================================================
; TD2VGA – biblioteka grafiki 8 bitów na piksel (tryb 13h) w miejscu planarnej biblioteki EGA
; w TD2EGA.EXE (segment 06c9). Asembler: NASM, procesor 286.
;
; Zasada: kod gry zostaje oryginalny. Każde wejście biblioteki (adresy z ref/.../platform.md 2.1)
; dostaje „jmp near” do nowej procedury, która ma tę samą konwencję wywołania (far, C, argumenty
; od [bp+6]) i ten sam deskryptor celu pod CS:AF3A (gra wpisuje tam clip_y0/clip_y1).
;
; Model 8bpp:
;  * ekran: A000h, 320 bajtów na wiersz; deskryptor ekranu CS:AF54 (tablica wierszy y*320);
;  * bufory (gfx_create_buffer): jeden blok, nagłówek 16 B pod seg:0000, piksele od seg:0010,
;    wiersz y pod 10h + y*szer; wszystkie 4 „segmenty planów” deskryptora = ten sam segment;
;  * sprite 8bpp: nagłówek jak w grze (w = szerokość w jednostkach 8 px), mapa planów
;    00 00 00 C8 (słowo +0Eh = C800h), piksele wierszami, 8*w bajtów na wiersz;
;  * sprite'y gry zostają planarne (4 bity); blitter rozwija wiersz do bajtów i przelicza go
;    tablicą T[16] zależną od operacji, tak by dolne 4 bity wyniku były identyczne z EGA.
;  * kolory 0–15 = standardowa paleta EGA w DAC; gfx_set_palette programuje DAC.
;
; Sekcje: „e_XXXX” – skok w miejscu wejścia (3 B), „p_XXXX” – łatki w kodzie gry,
; „s_*” – kod i dane w martwych obszarach starej biblioteki. Granice obszarów sprawdza build.py (mapa NASM).
; =============================================================================================
cpu 286
bits 16
org 0

; --- deskryptor bieżącego celu (kopia, CS) ---
%define CUR        0AF3Ah
%define CUR_SEG    0AF3Ch
%define CUR_ROWTAB 0AF44h
%define CUR_X0     0AF46h
%define CUR_X1     0AF48h
%define CUR_Y0     0AF4Ah
%define CUR_Y1     0AF4Ch
%define CUR_STRIDE 0AF4Eh
%define SCR        0AF54h
%define SCR_ROWS   0AF6Eh
%define POOL_TOP   0B269h
%define POOL_END   0BA3Bh
%define FATAL_ROWS 0B25Dh          ; zostawiony kawałek oryginału: fatal("OUT OF ROW TABLE SPACE")
%define RESERVEMEM 070A3h          ; reservememory(name, paras) -> DX:AX (far, ten sam segment)
%define S_WINDOW   068B0h          ; DS: "WINDOW"
%define CHUNKY_PM  0C800h
%define MP_MARK    0D8h           ; bajt +0Fh sprite'a wieloplanowego VGA (etap 2)

; --- DGROUP: stan tekstu ---
%define T_FG     6820h
%define T_BG     6822h
%define T_MARGIN 6824h
%define T_X      6826h
%define T_Y      6828h
%define T_GLYPHH 682Ch
%define T_FONT   682Eh
%define T_ADVX   6832h
%define T_ADVY   6834h
%define T_ON     6836h
%define PAL_GAME 6848h

; --- DGROUP: rysowanie drogi (scene_render) ---
%define SPAN_X    09C0h
%define VIEW_W    5348h
%define ROW_SKIP  0702h
%define PLANE0    5420h

%macro ENTRY 2
section e_%1 start=%1 vstart=%1
    jmp near %2
%endmacro

; ---------------------------------------------------------------------------------------------
; Wejścia biblioteki
; ---------------------------------------------------------------------------------------------
ENTRY 07D7Ch, h_and_clip_hot
ENTRY 07D9Ch, h_and_clip_raw
ENTRY 07DBCh, h_and_clip_own
ENTRY 0808Ah, h_and_hot
ENTRY 080AAh, h_and_raw
ENTRY 080CAh, h_and_own
ENTRY 0840Ah, h_clear_screen
ENTRY 0843Eh, h_clear_clip
ENTRY 08582h, h_draw_line
ENTRY 089A2h, h_fill_rect_clip
ENTRY 08A0Ch, h_fill_rect
ENTRY 08CD8h, h_dissolve4
ENTRY 08F12h, h_dissolve8
ENTRY 090E8h, h_init
ENTRY 0916Ch, h_copy_clip_hot
ENTRY 091A4h, h_copy_clip_raw
ENTRY 091D6h, h_copy_clip_own
ENTRY 09C58h, h_copy_hot
ENTRY 09C90h, h_copy_raw
ENTRY 09CC2h, h_copy_own
ENTRY 0A530h, h_draw_text
ENTRY 0A547h, h_text_at
ENTRY 0A6D8h, h_or_clip_hot
ENTRY 0A6F8h, h_or_clip_raw
ENTRY 0A718h, h_or_clip_own
ENTRY 0A9D2h, h_or_hot
ENTRY 0A9F2h, h_or_raw
ENTRY 0AA12h, h_or_own
ENTRY 0ABFAh, h_set_palette
ENTRY 0758Ah, h_music_play
ENTRY 075EAh, h_music_tick
ENTRY 06059h, h_timer_rate
ENTRY 00B0Dh, h_ground
ENTRY 06099h, h_timer_common
ENTRY 0610Ah, h_timer_restore
ENTRY 0AC1Ch, h_grab_hot
ENTRY 0AC40h, h_grab_raw
ENTRY 0AC64h, h_grab_own
ENTRY 0AE62h, h_scroll_flush
ENTRY 0B0FEh, h_create_buffer
ENTRY 0BA3Ch, h_plot
ENTRY 0BAC8h, h_xor_clip_hot
ENTRY 0BAE8h, h_xor_clip_raw
ENTRY 0BB08h, h_xor_clip_own
ENTRY 0C132h, h_xor_hot
ENTRY 0C152h, h_xor_raw
ENTRY 0C172h, h_xor_own
ENTRY 0C784h, h_grab_screen
ENTRY 0C984h, h_draw_line_or

; ---------------------------------------------------------------------------------------------
; Łatki w kodzie gry (scene_render)
; ---------------------------------------------------------------------------------------------
; span_fill_to (near): AX = koniec, BX = kolor, DI = bieżący piksel wiersza
section p_0c17 start=0C17h vstart=0C17h
    jmp near span_fill

; znaczniki pasów (widok z przodu i lusterko): piksel = 14 / 15 pod ES:[BX+DI], BX = x
%macro MARK 3          ; adres, koniec (skok), kolor EGA (przez mapę widoku vtab)
section p_%1 start=%1 vstart=%1
    mov bx, ax
    mov es, [PLANE0]
    push ax
    mov al, [cs:vtab+%3]
    mov [es:bx+di], al
    pop ax
    jmp %2
%endmacro
MARK 0DA9h, 0DDBh, 0Eh
MARK 0DF9h, 0E26h, 0Fh
MARK 0E3Ah, 0E67h, 0Fh
MARK 029EEh, 02A20h, 0Eh
MARK 02A3Eh, 02A6Bh, 0Fh
MARK 02A7Fh, 02AACh, 0Fh

; stage_load (1C8F): kolory z DAT (1CB1..1CD5) – wywołanie stage_cols, które ładuje też paletę etapu
section p_1cb1 start=1CB1h vstart=1CB1h
    call stage_cols
    jmp near 1CD5h

; present_main_view: nakładka deski Amigi przed kopią widoku (hood_present)
section p_0094 start=0094h vstart=0094h
    jmp near hood_present

; znacznik kierownicy: statyczny sprite DS:2F7C (planarny 16x4) przeniesiony do CS (8bpp)
section p_3c41 start=3C41h vstart=3C41h
    mov cx, marker_spr
section p_3c4c start=3C4Ch vstart=3C4Ch
    push cs
section p_3ccf start=3CCFh vstart=3CCFh
    mov ax, marker_spr
section p_3cd4 start=3CD4h vstart=3CD4h
    push cs

; ---------------------------------------------------------------------------------------------
; Dźwięk cyfrowy z Amigi (td2edit/vga/sound.py): Sound Blaster 220h, DMA 1, IRQ wykrywane przy starcie
; (sb_irqdet: 3, 5, 7, 2 = 9, 10; bez przerwania – sample wyłączone, gra nie czeka), 8 bitów, pojedyncze bloki DMA (14h), następny blok z przerwania. Próbki leżą w zasobach
; archiwów, które gra i tak wtedy trzyma w pamięci: 20h B pustego sprite'a, u16 długość,
; u16 częstotliwość, u16 pętla, PCM bez znaku. Wyzwalacze – podmienione adresy wywołań far
; (build.FAR_CALLS):
;   00c0:0337 res_find(acc, "bull")             -> snd_acc   „Accolade Presents”, gdy rusza pasek
;   00c0:0255 screen_reveal(1) w title_screen   -> snd_title „The Duel, Test Drive II”
;   0143:0454 timer_add_routine(showroom_tick)  -> snd_eng   silnik (odjazd z salonu), wysokość
;                                                            rośnie z showroom_speed (DS:02DE)
;   0143:05a3 timer_remove_routine(...)         -> snd_eng_off
; Bez odpowiedzi DSP – cisza jak dawniej. timer_restore (wyjście z gry) – snd_off.
; ---------------------------------------------------------------------------------------------
%define SB_BASE   220h
%define SHOW_SPD  02DEh
ENTRY 080CDh, snd_acc
ENTRY 080D0h, snd_title
ENTRY 080D3h, snd_eng
ENTRY 080D6h, snd_eng_off
ENTRY 080D9h, snd_find_play             ; dla testów (emulator)
ENTRY 080DCh, snd_start                 ; kod w s_hood
ENTRY 080DFh, snd_frame                 ; kod w s_hood

section s_snd start=080E2h vstart=080E2h
snd_acc:                                ; accolade_screen: archiwum w [bp-6]
    push ax
    push dx
    mov ax, 'sa'
    mov dx, 'cc'
    push bx
    push es
    les bx, [bp-6]
    call snd_find_play
    pop es
    pop bx
    pop dx
    pop ax
    jmp near 6E59h                      ; res_find

snd_title:                              ; title_screen: archiwum (już zwolnione, nietknięte) w [bp-0Ah]
    push ax
    push dx
    mov ax, 'st'
    mov dx, 'tl'
    push bx
    push es
    les bx, [bp-0Ah]
    call snd_find_play
    mov ax, cs
    sub ax, 06C9h                       ; segment 0000 gry
    mov [cs:snd_rvl+2], ax
    pop es
    pop bx
    pop dx
    pop ax
    jmp far [cs:snd_rvl]                ; screen_reveal (0000:0000)

snd_eng:                                ; showroom_drive: odjazd dopiero po końcu rozrusznika (AX roboczy)
    sti
    in al, 60h
    mov ah, al
.w:
    cmp byte [cs:snd_busy], 0           ; bez SB / bez animacji (auto przejeżdża) – od razu dalej
    je .go
    in al, 60h
    cmp al, ah
    je .w
    mov ah, al
    test al, 80h
    jnz .w
    call snd_stop                       ; wciśnięty klawisz – bez czekania
.go:
    jmp near 614Ch                      ; timer_add_routine

snd_eng_off:
    call snd_stop
    jmp near 6180h                      ; timer_remove_routine

; ES:BX = archiwum (0:0 = brak), AX:DX = nazwa zasobu; zachowuje rejestry
snd_find_play:
    pusha
    push es
    mov [cs:snd_ds], ds
    push ax
    push dx
    call snd_init                       ; niszczy AX, CX, DX
    pop dx
    pop ax
    cmp byte [cs:snd_st], 1
    jne .x
    mov cx, es
    or cx, bx
    jz .x
    mov cx, [es:bx+4]
    jcxz .x
    lea di, [bx+6]
.f:
    cmp [es:di], ax
    jne .n
    cmp [es:di+2], dx
    je .found
.n:
    add di, 4
    loop .f
.x:
    jmp .out
.found:
    mov cx, [es:bx+4]
    shl cx, 2
    add di, cx                          ; offset zasobu (u32) za nazwami
    shl cx, 1
    add cx, 6 + 20h
    add cx, bx
    mov ax, [es:di]
    mov dx, [es:di+2]
    add ax, cx
    adc dx, 0                           ; DX:AX = od ES:0
    mov cx, es
    mov si, cx
    shl cx, 4
    shr si, 12
    add ax, cx
    adc dx, si                          ; DX:AX = adres fizyczny nagłówka
    mov si, ax
    and si, 0Fh
    mov cx, ax
    shr cx, 4
    mov di, dx
    shl di, 12
    or cx, di
    mov es, cx                          ; ES:SI = długość, częstotliwość, pętla
    add ax, 6
    adc dx, 0
    cli
    mov [cs:snd_lin], ax
    mov [cs:snd_lin+2], dx
    mov [cs:snd_beg], ax
    mov [cs:snd_beg+2], dx
    mov ax, [es:si]
    mov [cs:snd_rem], ax
    mov [cs:snd_tot], ax
    mov cx, [es:si+4]
    jcxz .nl
    mov cx, ax
.nl:
    mov [cs:snd_len], cx
    mov ax, [es:si+2]
    mov [cs:snd_rate], ax
    mov ah, 0D0h                        ; zatrzymaj bieżący blok
    call dsp_w
    mov byte [cs:snd_busy], 1
    call snd_block
    sti
.out:
    pop es
    popa
    ret

; następny blok DMA (przerwania wyłączone): do granicy strony 64 KB, w pętli najwyżej 256 B
snd_block:
    mov cx, [cs:snd_rem]
    or cx, cx
    jnz .go
    mov cx, [cs:snd_len]                ; koniec próbki: pętla od początku albo cisza
    jcxz .ret
    mov ax, [cs:snd_beg]
    mov [cs:snd_lin], ax
    mov ax, [cs:snd_beg+2]
    mov [cs:snd_lin+2], ax
    mov [cs:snd_rem], cx
    jmp .go
.ret:
    mov byte [cs:snd_busy], 0           ; nic więcej do grania
    ret
.go:
    mov ax, [cs:snd_lin]
    neg ax
    jz .b1
    cmp cx, ax
    jbe .b1
    mov cx, ax
.b1:
    cmp word [cs:snd_len], 0
    je .b2
    cmp cx, 256
    jbe .b2
    mov cx, 256
.b2:
    mov al, 5
    out 0Ah, al                         ; maska kanału 1
    xor al, al
    out 0Ch, al
    mov al, 49h                         ; pojedynczy, odczyt z pamięci, kanał 1
    out 0Bh, al
    mov ax, [cs:snd_lin]
    out 02h, al
    mov al, ah
    out 02h, al
    mov al, [cs:snd_lin+2]
    out 83h, al
    mov ax, cx
    dec ax
    out 03h, al
    mov al, ah
    out 03h, al
    mov al, 1
    out 0Ah, al
    add [cs:snd_lin], cx
    adc word [cs:snd_lin+2], 0
    sub [cs:snd_rem], cx
    mov bx, [cs:snd_rate]
    cmp word [cs:snd_len], 0
    je .r
    push es
    mov es, [cs:snd_ds]
    mov ax, [es:SHOW_SPD]
    pop es
    cmp ax, 200
    jbe .s
    mov ax, 200
.s:
    mul bx
    mov al, ah
    mov ah, dl
    add bx, ax                          ; silnik: rate * (1 + prędkość/256)
.r:
    mov dx, 0Fh
    mov ax, 4240h
    div bx                              ; 1 000 000 / rate
    neg al                              ; stała czasu 256 - ...
    mov bl, al
    mov ah, 40h
    call dsp_w
    mov ah, bl
    call dsp_w
    dec cx
    mov ah, 14h
    call dsp_w
    mov ah, cl
    call dsp_w
    mov ah, ch
    call dsp_w
    ret

snd_irq:
    push ax
    push bx
    push cx
    push dx
    mov dx, SB_BASE + 0Eh
    in al, dx                           ; potwierdzenie DSP
    call snd_block
    call sb_eoi
    pop dx
    pop cx
    pop bx
    pop ax
    iret

; AH -> DSP; zachowuje rejestry poza AL
dsp_w:                          ; prawdziwy DSP 1.x/2.0 po D1h/D3h (głośnik) nie przyjmuje poleceń do ~110 ms;
    push cx                     ; wcześniej po 2000 odczytach (kilka ms) kolejne bajty (stała czasu,
    push dx                     ; długość bloku) ginęły: gruby głos, urwany łańcuch bloków, zawieszenie.
    push bx                     ; Teraz do 4 x 65536 odczytów (ISA ~1 us: ponad 200 ms)
    mov dx, SB_BASE + 0Ch
    mov bx, 4
.l:
    xor cx, cx
.w:
    in al, dx
    test al, 80h
    jz .o
    loop .w
    dec bx
    jnz .l
.o:
    mov al, ah
    out dx, al
    pop bx
    pop dx
    pop cx
    ret

; raz: reset DSP, głośnik, przerwanie IRQ 7
snd_init:
    cmp byte [cs:snd_st], 0
    jne .r
    mov byte [cs:snd_st], 0FFh
    mov dx, SB_BASE + 6
    mov al, 1
    out dx, al
    mov cx, 40
.d:
    in al, dx
    loop .d
    xor al, al
    out dx, al
    mov dx, SB_BASE + 0Eh
    mov cx, 2000
.w:
    in al, dx
    test al, 80h
    jnz .rd
    loop .w
    ret
.rd:
    mov dx, SB_BASE + 0Ah
    in al, dx
    cmp al, 0AAh
    jne .r
    mov ah, 0D1h
    call dsp_w
    call sb_irqdet              ; AL = IRQ karty (0 = brak przerwania: snd_st zostaje FFh)
    or al, al
    jz .r
    call sb_hook
    mov byte [cs:snd_st], 1
.r:
    ret

snd_stop:
    cmp byte [cs:snd_st], 1
    jne .r
    push ax
    cli
    mov word [cs:snd_rem], 0
    mov word [cs:snd_len], 0
    mov byte [cs:snd_busy], 0
    mov ah, 0D0h
    call dsp_w
    sti
    pop ax
.r:
    ret

; wyjście z gry: cisza, stary wektor i maska IRQ 7
snd_off:
    cmp byte [cs:snd_st], 1
    jne .r
    call snd_stop
    push ax
    push es
    cli
    call sb_unhook
    sti
    mov ah, 0D3h
    call dsp_w
    mov byte [cs:snd_st], 0
    pop es
    pop ax
.r:
    ret

; IF = 0: dawny bit maski i wektor; niszczy AX, ES
sb_unhook:
    push bx
    push dx
    mov dx, [cs:sb_pic]
    in al, dx
    mov ah, [cs:sb_bit]
    mov bl, ah
    not ah
    and al, ah
    and bl, [cs:snd_pic]
    or al, bl
    out dx, al
    xor ax, ax
    mov es, ax
    mov bx, [cs:sb_vec]
    mov ax, [cs:snd_old]
    mov [es:bx], ax
    mov ax, [cs:snd_old+2]
    mov [es:bx+2], ax
    pop dx
    pop bx
    ret

sb_eoi:                         ; koniec przerwania karty (IRQ 8-15: także 8259 podrzędny)
    mov al, 20h
    cmp byte [cs:sb_vec+1], 0
    je .m
    out 0A0h, al
.m:
    out 20h, al
    ret

sb_vec:   dw 3Ch                ; 4 * wektor przerwania karty
sb_pic:   dw 21h                ; port maski 8259
sb_bit:   db 80h                ; bit IRQ w masce

snd_st:   db 0                          ; 0 = nie sprawdzony, 1 = SB, FFh = brak
snd_pic:  db 0
snd_busy: db 0                          ; 1 = blok DMA w toku albo jeszcze do zagrania
snd_ds:   dw 0
snd_rate: dw 0
snd_rem:  dw 0
snd_tot:  dw 0                          ; długość ostatniej próbki (snd_start)
snd_len:  dw 0                          ; długość pętli (0 = bez pętli)
snd_lin:  dw 0, 0
snd_beg:  dw 0, 0
snd_old:  dw 0, 0
snd_rvl:  dw 0, 0

; ---------------------------------------------------------------------------------------------
; Deskryptory: bieżący (CS:AF3A), ekran (CS:AF54), wiersze ekranu (CS:AF6E)
; ---------------------------------------------------------------------------------------------
section s_desc start=CUR vstart=CUR
%rep 2
    dw 0, 0A000h, 0A000h, 0A000h, 0A000h, SCR_ROWS, 0, 40, 0, 200, 320, 0, 320
%endrep
%assign y 0
%rep 200
    dw y*320
%assign y y+1
%endrep

; =============================================================================================
; Blitter: 24 wejścia = 4 operacje × (z clipem / bez) × (hot / raw / own)
; =============================================================================================
section s_blit start=091D9h vstart=091D9h

; operacje
%define OP_COPY 0
%define OP_OR   1
%define OP_AND  2
%define OP_XOR  3

%macro BLITH 4         ; nazwa, operacja, clip, tryb (0 hot, 1 raw, 2 own)
%1: mov ax, (%3 << 8) | %2
    mov bl, %4
    jmp blit_common
%endmacro
BLITH h_copy_clip_hot, OP_COPY, 1, 0
BLITH h_copy_clip_raw, OP_COPY, 1, 1
BLITH h_copy_clip_own, OP_COPY, 1, 2
BLITH h_or_clip_hot,   OP_OR,   1, 0
BLITH h_or_clip_raw,   OP_OR,   1, 1
BLITH h_or_clip_own,   OP_OR,   1, 2
BLITH h_and_clip_hot,  OP_AND,  1, 0
BLITH h_and_clip_raw,  OP_AND,  1, 1
BLITH h_and_clip_own,  OP_AND,  1, 2
BLITH h_xor_clip_hot,  OP_XOR,  1, 0
BLITH h_xor_clip_raw,  OP_XOR,  1, 1
BLITH h_xor_clip_own,  OP_XOR,  1, 2
BLITH h_copy_hot,      OP_COPY, 0, 0
BLITH h_copy_raw,      OP_COPY, 0, 1
BLITH h_copy_own,      OP_COPY, 0, 2
BLITH h_or_hot,        OP_OR,   0, 0
BLITH h_or_raw,        OP_OR,   0, 1
BLITH h_or_own,        OP_OR,   0, 2
BLITH h_and_hot,       OP_AND,  0, 0
BLITH h_and_raw,       OP_AND,  0, 1
BLITH h_and_own,       OP_AND,  0, 2
BLITH h_xor_hot,       OP_XOR,  0, 0
BLITH h_xor_raw,       OP_XOR,  0, 1
BLITH h_xor_own,       OP_XOR,  0, 2

; zmienne lokalne (względem BP; [bp-2..-6] = ds, si, di)
%define L_OP     bp-8
%define L_CLIP   bp-10
%define L_PX     bp-12
%define L_PY     bp-14
%define L_X0     bp-16
%define L_X1     bp-18
%define L_Y0     bp-20
%define L_Y1     bp-22
%define L_SW     bp-24
%define L_N      bp-26
%define L_ROWS   bp-28
%define L_SX     bp-30
%define L_SY     bp-32
%define L_DST    bp-34
%define L_DSTEP  bp-36
%define L_BLKSZ  bp-38
%define L_NBLK   bp-40
%define L_SPR    bp-42
%define L_K8     bp-44
%define L_W      bp-46
%define L_FAST   bp-48
%define L_DIRECT bp-50
%define L_SXB    bp-52
%define L_SIZE   52

; AL = operacja, AH = clip, BL = tryb pozycji; na stosie: adres powrotu far, (off, seg [, x, y])
blit_common:
    cmp word [cs:CUR_SEG], 0A000h
    jne .offscr
    call dyn_flush
.offscr:
    push bp
    mov bp, sp
    push ds
    push si
    push di
    sub sp, L_SIZE - 6
    cld
    mov cl, ah
    xor ah, ah
    mov [L_OP], ax
    mov al, cl
    mov [L_CLIP], ax
    lds si, [bp+6]
    mov [L_SPR], si
    cmp bl, 2
    jne .not_own
    mov ax, [si+8]
    mov dx, [si+10]
    jmp .pos
.not_own:
    mov ax, [bp+10]
    mov dx, [bp+12]
    or bl, bl
    jnz .pos
    sub ax, [si+4]
    sub dx, [si+6]
.pos:
    mov [L_PX], ax
    mov [L_PY], dx
    mov cx, [si]
    shl cx, 3
    mov [L_SW], cx
    mov [L_X0], ax
    add ax, cx
    mov [L_X1], ax
    mov [L_Y0], dx
    add dx, [si+2]
    mov [L_Y1], dx
    cmp byte [L_CLIP], 0
    je .clipped
    mov ax, [cs:CUR_X0]
    shl ax, 3
    cmp [L_X0], ax
    jge .c1
    mov [L_X0], ax
.c1:
    mov ax, [cs:CUR_X1]
    shl ax, 3
    cmp [L_X1], ax
    jle .c2
    mov [L_X1], ax
.c2:
    mov ax, [cs:CUR_Y0]
    cmp [L_Y0], ax
    jge .c3
    mov [L_Y0], ax
.c3:
    mov ax, [cs:CUR_Y1]
    cmp [L_Y1], ax
    jle .clipped
    mov [L_Y1], ax
.clipped:
    mov ax, [L_X1]
    sub ax, [L_X0]
    jle blit_ret
    mov [L_N], ax
    mov ax, [L_Y1]
    sub ax, [L_Y0]
    jle blit_ret
    mov [L_ROWS], ax
    mov ax, [L_X0]
    sub ax, [L_PX]
    mov [L_SX], ax
    mov ax, [L_Y0]
    sub ax, [L_PY]
    mov [L_SY], ax
    mov ax, [L_Y0]
    imul word [cs:CUR_STRIDE]
    mov bx, [cs:CUR_ROWTAB]
    add ax, [cs:bx]
    add ax, [L_X0]
    mov [L_DST], ax
    mov ax, [cs:CUR_STRIDE]
    sub ax, [L_N]
    mov [L_DSTEP], ax
    cmp byte [si+0Fh], MP_MARK
    jne .not_mp
    jmp mp_src
.not_mp:
    cmp word [si+0Eh], CHUNKY_PM
    jne planar_src
    ; ---- źródło 8bpp ----
    mov ax, [L_SY]
    mul word [L_SW]
    add ax, 10h
    add ax, si
    add ax, [L_SX]
    mov si, ax
    mov ax, [L_SW]
    sub ax, [L_N]
    mov [L_BLKSZ], ax           ; krok źródła
    mov es, [cs:CUR_SEG]
    mov di, [L_DST]
    mov dx, [L_ROWS]
    mov bx, [L_OP]
.row:
    mov cx, [L_N]
    or bl, bl
    jnz .notcopy
    shr cx, 1
    rep movsw
    adc cx, cx
    rep movsb
    jmp .next
.notcopy:
    cmp bl, OP_OR
    jne .notor
.orl:
    lodsb
    or [es:di], al
    inc di
    loop .orl
    jmp .next
.notor:
    cmp bl, OP_AND
    jne .xorl
.andl:                          ; cel 0Fh (maska „przepuść” z EGA, np. zakończenie: bufor masek
    lodsb                       ; AND stacja) = cały bajt źródła; dla 0–15 bez zmian, bo 15 AND x = x
    cmp byte [es:di], 0Fh
    jne .and1
    mov [es:di], al
    jmp .and2
.and1:
    and [es:di], al
.and2:
    inc di
    loop .andl
    jmp .next
.xorl:
    lodsb
    xor [es:di], al
    inc di
    loop .xorl
.next:
    add di, [L_DSTEP]
    add si, [L_BLKSZ]
    dec dx
    jnz .row
blit_ret:
    lea sp, [bp-6]
    pop di
    pop si
    pop ds
    pop bp
    retf

; ---- źródło planarne (sprite gry) ----
planar_src:
    mov al, [si]
    mul byte [si+2]             ; (u8)w * (u8)h, jak gra
    mov bl, [si+0Fh]
    shr bl, 4
    xor bh, bh
    add ax, bx
    mov [L_BLKSZ], ax
    xor cx, cx                  ; liczba bloków
    xor dl, dl                  ; W: plany z bloków
    lea bx, [si+0Ch]
.mk:
    cmp cx, 4
    je .mkdone
    mov al, [bx]
    and al, 0Fh
    jz .mkdone
    or dl, al
    inc cx
    inc bx
    jmp .mk
.mkdone:
    mov [L_NBLK], cx
    mov [L_W], dl
    mov bh, [si+0Ch]
    shr bh, 4                   ; C0: plany zerowane
    mov dh, [si+0Dh]
    shr dh, 4                   ; C1: plany ustawiane / odwracane
    ; T, K8 i rodzaj ścieżki zależą tylko od (operacja, liczba bloków, C0, C1, W): pamięć ostatniego
    mov al, [L_OP]
    mov ah, cl
    cmp ax, [cs:tkey]
    jne .tbuild
    mov al, bh
    mov ah, dh
    cmp ax, [cs:tkey+2]
    jne .tbuild
    cmp dl, [cs:tkey+4]
    jne .tbuild
    mov ax, [cs:tk8]
    mov [L_K8], ax
    mov ax, [cs:tfast]
    mov [L_FAST], ax
    jmp .tready
.tbuild:
    mov al, [L_OP]
    mov ah, cl
    mov [cs:tkey], ax
    mov al, bh
    mov ah, dh
    mov [cs:tkey+2], ax
    mov [cs:tkey+4], dl
    ; tablica T[s] dla s = 0..15
    push cs
    pop es
    mov di, ttab
    mov bl, [L_OP]
    xor cl, cl
.tl:
    mov al, cl
    cmp bl, OP_OR
    je .t_or
    cmp bl, OP_AND
    je .t_and
    cmp bl, OP_XOR
    je .t_xor
    mov ah, dl                  ; COPY: (C1 & ~W) | s
    not ah
    and ah, dh
    or al, ah
    jmp .t_st
.t_or:
    or al, dh
    jmp .t_st
.t_xor:
    xor al, dh
    jmp .t_st
.t_and:                         ; (s | ~W) & ~C0, 15 -> FF (pełna przezroczystość)
    mov ah, dl
    not ah
    or al, ah
    mov ah, bh
    not ah
    and al, ah
    and al, 0Fh
    cmp al, 0Fh
    jne .t_st
    mov al, 0FFh
.t_st:
    stosb
    inc cl
    cmp cl, 16
    jb .tl
    ; K8 (COPY): bity celu zachowane
    mov al, bh
    or al, dh
    or al, dl
    and al, 0Fh
    mov ah, al
    not al
    and al, 0Fh
    cmp ah, 0Fh
    je .k8
    or al, 0F0h
.k8:
    xor ah, ah
    mov [L_K8], ax
    mov [cs:tk8], ax
    ; szybka ścieżka: 1 = T tożsamościowe (i bez zachowanych bitów przy COPY), 2 = maska AND 00/FF
    xor ax, ax
    mov bl, [L_OP]
    cmp bl, OP_AND
    jne .f_id
    cmp word [L_NBLK], 1        ; maska AND: jeden blok na wszystkie plany, bez C0
    jne .f_store
    cmp byte [L_W], 0Fh
    jne .f_store
    or bh, bh
    jnz .f_store
    mov al, 2
    jmp .f_store
.f_id:
    cmp bl, OP_COPY
    jne .f_cmp
    cmp byte [L_K8], 0
    jne .f_store
.f_cmp:
    xor bx, bx
.f_l:
    cmp [cs:bx+ttab], bl
    jne .f_store
    inc bx
    cmp bx, 16
    jb .f_l
    mov al, 1
.f_store:
    mov [L_FAST], ax
    mov [cs:tfast], ax
.tready:
    ; bezpośrednio do celu: wiersz bez przycięcia w środku bajtu, co najmniej jeden blok
    mov word [L_DIRECT], 0
    cmp word [L_FAST], 0
    je .f_done
    mov ax, [L_SX]
    or ax, [L_N]
    test ax, 7
    jnz .f_done
    cmp word [L_NBLK], 0
    je .f_done
    mov ax, [L_SX]
    shr ax, 3
    mov [L_SXB], ax
    mov word [L_DIRECT], 1
.f_done:
    cmp byte [L_DIRECT], 0
    je .prow
    ; --- bezpośrednio, blok po bloku (OR/XOR rozdzielne, COPY: pierwszy blok MOV, maska AND 00/FF) ---
    mov si, [L_SPR]
    mov ax, [L_SY]
    mul word [si]
    add ax, si
    add ax, 10h
    add ax, [L_SXB]
    mov [L_SXB], ax             ; odtąd: początek pierwszego wiersza bloku 0
    mov es, [cs:CUR_SEG]
    xor bx, bx
.dblk:
    push bx
    call blk_tab
    mov al, [L_OP]
    or al, al
    jnz .dop_n
    mov al, 89h                 ; COPY: pierwszy blok MOV, kolejne OR
    or bx, bx
    jz .dop
    mov al, 09h
    jmp .dop
.dop_n:
    mov bl, al
    xor bh, bh
    mov al, [cs:bx+op_codes]
.dop:
    call set_op
    mov si, [L_SPR]
    mov dx, [si]                ; w (krok wiersza w bloku)
    mov si, [L_SXB]
    mov di, [L_DST]
    mov bx, [L_ROWS]
.drow:
    push si
    push di
    push bx
    push dx
    mov cx, [L_N]
    shr cx, 3
    call expand_or
    pop dx
    pop bx
    pop di
    pop si
    add si, dx
    add di, [cs:CUR_STRIDE]
    dec bx
    jnz .drow
    mov ax, [L_BLKSZ]
    add [L_SXB], ax
    pop bx
    inc bx
    cmp bx, [L_NBLK]
    jb .dblk
    mov al, 09h
    call set_op
    jmp blit_ret
.prow:
    ; wiersz sprite'a [L_SY] -> rowbuf (8*w bajtów, wartości 0..15 albo 00/FF)
    push cs
    pop es
    mov di, rowbuf
    mov cx, [L_SW]
    shr cx, 1
    xor ax, ax
    rep stosw
    mov si, [L_SPR]
    mov ax, [L_SY]
    mul word [si]               ; DX zniszczony
    add ax, si
    add ax, 10h                 ; początek wiersza w bloku 0
    mov bx, [L_NBLK]
    or bx, bx
    jz .apply
    xor bx, bx
.blk:
    push ax
    push bx
    mov si, ax                  ; wiersz w bloku k
    call blk_tab
    mov di, [L_SPR]
    mov cx, [di]                ; w (bajty)
    mov di, rowbuf
    call expand_or
    pop bx
    pop ax
    add ax, [L_BLKSZ]
    inc bx
    cmp bx, [L_NBLK]
    jb .blk
.apply:
    push ds
    push cs
    pop ds
    mov si, rowbuf
    add si, [L_SX]
    mov es, [CUR_SEG]
    mov di, [L_DST]
    mov cx, [L_N]
    mov al, [L_OP]
    cmp byte [L_FAST], 0
    je .slow
    ; --- słowami ---
    mov dx, cx
    and dx, 1
    shr cx, 1
    or al, al
    jnz .w_notcopy
    rep movsw
    or dx, dx
    jz .p_next
    movsb
    jmp .p_next
.w_notcopy:
    jcxz .w_tail
    cmp al, OP_OR
    jne .w_notor
.w_or:
    lodsw
    or ax, [es:di]
    stosw
    loop .w_or
    jmp .w_tail
.w_notor:
    cmp al, OP_AND
    jne .w_xor
.w_and:
    lodsw
    and ax, [es:di]
    stosw
    loop .w_and
    jmp .w_tail
.w_xor:
    lodsw
    xor ax, [es:di]
    stosw
    loop .w_xor
.w_tail:                        ; nieparzysty ostatni piksel (wartość już przeliczona)
    or dx, dx
    jz .p_next
    mov ah, [L_OP]
    lodsb
    cmp ah, OP_OR
    jne .wt_notor
    or [es:di], al
    jmp .p_next
.wt_notor:
    cmp ah, OP_AND
    jne .wt_xor
    and [es:di], al
    jmp .p_next
.wt_xor:
    xor [es:di], al
    jmp .p_next
.slow:
    mov bx, ttab
    mov dl, [L_K8]
    or al, al
    jnz .p_notcopy
    or dl, dl
    jnz .p_keep
.p_copy:
    lodsb
    xlatb
    stosb
    loop .p_copy
    jmp .p_next
.p_keep:
    lodsb
    xlatb
    mov ah, [es:di]
    and ah, dl
    or al, ah
    stosb
    loop .p_keep
    jmp .p_next
.p_notcopy:
    cmp al, OP_OR
    jne .p_notor
.p_or:
    lodsb
    xlatb
    or [es:di], al
    inc di
    loop .p_or
    jmp .p_next
.p_notor:
    cmp al, OP_AND
    jne .p_xor
.p_and:
    lodsb
    xlatb
    and [es:di], al
    inc di
    loop .p_and
    jmp .p_next
.p_xor:
    lodsb
    xlatb
    xor [es:di], al
    inc di
    loop .p_xor
.p_next:
    pop ds
    mov ax, [L_DST]
    add ax, [cs:CUR_STRIDE]
    mov [L_DST], ax
    inc word [L_SY]
    dec word [L_ROWS]
    jz .p_done
    jmp .prow
.p_done:
    jmp blit_ret

; Tablica półbajtów bloku BX (0..3) dla expand_or: ptab_static[maska], a dla maski AND 00/FF – nibtab.
; Zachowuje SI, BX; niszczy AX.
blk_tab:
    cmp byte [L_FAST], 2
    mov ax, nibtab
    je .set
    push bx
    push si
    mov si, [L_SPR]
    mov al, [si+bx+0Ch]
    and ax, 0Fh
    shl ax, 6
    add ax, ptab_static
    pop si
    pop bx
.set:
    jmp set_ptab

; Ustawia tablicę dla expand_or (AX = adres w CS): wpisuje ją w przemieszczenia instrukcji.
set_ptab:
    mov [cs:expand_or.i1+3], ax
    mov [cs:expand_or.i3+3], ax
    inc ax
    inc ax
    mov [cs:expand_or.i2+3], ax
    mov [cs:expand_or.i4+3], ax
    ret

; Operacja zapisu w expand_or (AL = kod: 09h OR, 21h AND, 31h XOR, 89h MOV).
set_op:
    mov [cs:expand_or.o1+1], al
    mov [cs:expand_or.o2+1], al
    mov [cs:expand_or.o3+1], al
    mov [cs:expand_or.o4+1], al
    ret

op_codes: db 09h, 09h, 21h, 31h     ; COPY (kolejne bloki), OR, AND, XOR

; Rozwinięcie wiersza bloku planarnego: DS:SI = bajty (CX = w), ES:DI = rowbuf; tablica z set_ptab.
; Piksel j bajtu: rowbuf |= (bit 7-j ? maska : 0); operację zmienia set_op (domyślnie OR).
; Niszczy AX, BX, CX, DX, SI, DI.
expand_or:
.l:
    lodsb
    mov bl, al
    and bx, 0F0h
    shr bx, 2
.i1: mov dx, [cs:bx+1234h]
.o1: or [es:di], dx
.i2: mov dx, [cs:bx+1236h]
.o2: or [es:di+2], dx
    mov bl, al
    and bx, 0Fh
    shl bx, 2
.i3: mov dx, [cs:bx+1234h]
.o3: or [es:di+4], dx
.i4: mov dx, [cs:bx+1236h]
.o4: or [es:di+6], dx
    add di, 8
    loop .l
    ret

tkey:  dw 0FFFFh, 0, 0          ; ostatnie (operacja, bloki), (C0, C1), W
tk8:   dw 0
tfast: dw 0

; tablice półbajtów z maską: ptab_static + 64*m, wpis n = 4 bajty (bit 3..0 półbajtu ? m : 0)
ptab_static:
%assign m 0
%rep 16
%assign n 0
%rep 16
    db ((n >> 3) & 1) * m, ((n >> 2) & 1) * m, ((n >> 1) & 1) * m, (n & 1) * m
%assign n n+1
%endrep
%assign m m+1
%endrep

; Napisy startowe (banner w s_misc). Wersja = td2edit.__version__ (pilnuje test).
%define VERSION "0.1"
ban_title: db "Test Drive 2: The Duel VGA patched v.", VERSION, " by HanJammer, Rusty Bits 2026", 13, 10, "$"
ban_sb:    db "Sound Blaster (220h, IRQ"
ban_irq:   db " ?, DMA 1): $"
ban_opl:   db "AdLib / OPL2 music: $"
ban_yes:   db "found", 13, 10, "$"
ban_no:    db "not found - PC speaker", 13, 10, "$"
ban_off:   db "off (/S) - PC speaker", 13, 10, "$"

; =============================================================================================
; Wypełnienia, punkty, tekst, paleta, inicjalizacja
; =============================================================================================

section s_misc start=09CC5h vstart=09CC5h

; fill_body: AX = x, DX = y, CX = w (>0), BX = h (>0), kolor w CS:fillcol. Bieżący cel.
fill_body:
    push di
    push ax
    mov ax, dx
    imul word [cs:CUR_STRIDE]
    mov di, ax
    pop ax
    add di, ax
    push bx
    mov bx, [cs:CUR_ROWTAB]
    add di, [cs:bx]
    pop bx
    mov es, [cs:CUR_SEG]
    mov al, [cs:fillcol]
    call vmap
    mov ah, al
    mov dx, [cs:CUR_STRIDE]
    sub dx, cx
    cld
.r:
    push cx
    shr cx, 1
    rep stosw
    adc cx, cx
    rep stosb
    pop cx
    add di, dx
    dec bx
    jnz .r
    pop di
    ret

; gfx_fill_rect(x, y, w, h, kolor) – bez clipu
h_fill_rect:
    push bp
    mov bp, sp
    mov cx, [bp+10]
    or cx, cx
    jle .ret
    mov bx, [bp+12]
    or bx, bx
    jle .ret
    mov al, [bp+14]
    and al, 0Fh
    mov [cs:fillcol], al
    mov ax, [bp+6]
    mov dx, [bp+8]
    call fill_body
.ret:
    pop bp
    retf

; gfx_fill_rect_clip(x, y, w, h, kolor) – clip [x0*8, x1*8) × [y0, y1)
h_fill_rect_clip:
    push bp
    mov bp, sp
    push si
    push di
    mov ax, [bp+6]              ; X
    mov dx, [bp+8]              ; Y
    mov cx, [bp+10]             ; W
    mov bx, [bp+12]             ; H
    mov si, [cs:CUR_X0]
    shl si, 3
    cmp si, ax
    jle .x1
    mov di, si
    sub di, ax
    mov ax, si
    cmp cx, di
    jle .ret
    sub cx, di
.x1:
    mov si, [cs:CUR_X1]
    shl si, 3
    mov di, ax
    add di, cx
    cmp di, si
    jle .y0
    sub di, si
    cmp cx, di
    jle .ret
    sub cx, di
.y0:
    mov si, [cs:CUR_Y0]
    cmp si, dx
    jle .y1
    mov di, si
    sub di, dx
    mov dx, si
    cmp bx, di
    jle .ret
    sub bx, di
.y1:
    mov si, [cs:CUR_Y1]
    mov di, dx
    add di, bx
    cmp di, si
    jle .go
    sub di, si
    cmp bx, di
    jle .ret
    sub bx, di
.go:
    or cx, cx
    jle .ret
    or bx, bx
    jle .ret
    push ax
    mov al, [bp+14]
    and al, 0Fh
    mov [cs:fillcol], al
    pop ax
    call fill_body
.ret:
    pop di
    pop si
    pop bp
    retf

; gfx_clear_clip(kolor) – cały prostokąt clipu
h_clear_clip:
    push bp
    mov bp, sp
    mov al, [bp+6]
    and al, 0Fh
    mov [cs:fillcol], al
    mov ax, [cs:CUR_X0]
    mov cx, [cs:CUR_X1]
    sub cx, ax
    jle .ret
    shl cx, 3
    shl ax, 3
    mov dx, [cs:CUR_Y0]
    mov bx, [cs:CUR_Y1]
    sub bx, dx
    jle .ret
    call fill_body
.ret:
    pop bp
    retf

; gfx_clear_screen(kolor) – zawsze cały ekran
h_clear_screen:
    push bp
    mov bp, sp
    push di
    mov ax, 0A000h
    mov es, ax
    xor di, di
    mov al, [bp+6]
    and al, 0Fh
    mov ah, al
    mov cx, 32000
    cld
    rep stosw
    pop di
    pop bp
    retf

; gfx_plot(x, y, kolor)
h_plot:
    push bp
    mov bp, sp
    mov bx, [bp+8]
    shl bx, 1
    add bx, [cs:CUR_ROWTAB]
    mov bx, [cs:bx]
    add bx, [bp+6]
    mov es, [cs:CUR_SEG]
    mov al, [bp+10]
    and al, 0Fh
    mov [es:bx], al
    pop bp
    retf

; gfx_draw_text(s, x, y) i tekst od kursora (s)
h_draw_text:
    push bp
    mov bp, sp
    mov ax, [bp+8]
    mov [T_X], ax
    mov ax, [bp+10]
    mov [T_Y], ax
    pop bp
h_text_at:
    push bp
    mov bp, sp
    push si
    push di
    cmp word [T_ON], 1
    jne .ret
    mov si, [bp+6]
    mov es, [cs:CUR_SEG]
    cld
.ch:
    lodsb
    or al, al
    jz .ret
    xor ah, ah
    mov bx, ax
    shl bx, 1
    add bx, [T_FONT]
    mov bx, [bx]
    or bx, bx
    jnz .draw
    cmp al, 0Dh
    je .nl
    cmp al, 0Ah
    jne .ch
.nl:
    mov ax, [T_MARGIN]
    mov [T_X], ax
    mov ax, [T_ADVY]
    add [T_Y], ax
    jmp .ch
.draw:
    push si
    mov si, [T_Y]
    shl si, 1
    add si, [cs:CUR_ROWTAB]
    mov di, [cs:si]
    mov ax, [T_X]
    and ax, 0FFF8h
    add di, ax
    mov cx, [T_GLYPHH]
    mov dl, [T_FG]
    and dl, 0Fh
    mov dh, [T_BG]
    and dh, 0Fh
.gr:
    mov ah, [bx]
    inc bx
    push cx
    mov cx, 8
.gp:
    mov al, dh
    shl ah, 1
    jnc .bg
    mov al, dl
.bg:
    stosb
    loop .gp
    pop cx
    add di, [cs:CUR_STRIDE]
    sub di, 8
    loop .gr
    pop si
    mov ax, [T_ADVX]
    add [T_X], ax
    jmp .ch
.ret:
    pop di
    pop si
    pop bp
    retf

; gfx_set_palette(tablica DS, 17 B wartości atrybutu EGA) -> DAC 0..15
h_set_palette:
    push bp
    mov bp, sp
    push si
    mov si, [bp+6]
    call dac_from_ega
    pop si
    pop bp
    retf

; DS:SI = 16 wartości EGA (tryb 200 linii: bit 0 B, 1 G, 2 R, 4 jasność; 6 = brąz)
dac_from_ega:
    cld
    mov dx, 3C8h
    xor al, al
    out dx, al
    inc dx
    mov cx, 16
.l:
    lodsb
    mov ah, al
    mov bl, 04h
    call .comp
    mov bl, 02h
    call .comp
    mov bl, 01h
    call .comp
    loop .l
    ret
.comp:                          ; AH = wartość, BL = bit składowej
    xor al, al
    test ah, bl
    jz .c1
    mov al, 2Ah
.c1:
    test ah, 10h
    jz .c2
    add al, 15h
.c2:
    cmp bl, 02h
    jne .c3
    mov bh, ah
    and bh, 17h
    cmp bh, 06h
    jne .c3
    mov al, 15h                 ; brąz zamiast ciemnożółtego
.c3:
    out dx, al
    ret

; gfx_init_ega -> tryb 13h, paleta gry
h_init:
    call banner                 ; pierwszy raz: nagłówek i karty dźwiękowe (jeszcze tryb tekstowy)
    push bp
    mov bp, sp
    push si
    mov ax, 40h
    mov es, ax
    mov ax, [es:10h]
    and ax, 0FFCFh
    or ax, 10h
    mov [es:10h], ax
    mov ax, 13h
    int 10h
    mov si, PAL_GAME
    call dac_from_ega
    push cs
    pop es
    mov di, pal_ids             ; tryb ustawiony od nowa: zakresy palety VGA do zaprogramowania
    mov cx, 12                  ; pal_ids + dyn_ids
    xor ax, ax
    rep stosw
    mov word [cs:dyn_pend], 0
    mov word [cs:dyn_pend+2], 0
    push ax
    push cs
    call h_clear_screen
    add sp, 2
    pop si
    pop bp
    retf


; ---------------------------------------------------------------------------------------------
; Sprite wieloplanowy VGA (etap 2). Nagłówek 16 B jak w grze, potem:
;   +0Ch u8 liczba bloków (0..8), +0Dh u8 plany stałe 1, +0Eh u8 flagi (bit 0: OR/XOR = nałożenie
;   tam, gdzie LUT[v] ≠ 0 – np. światła stopu rysowane przez grę XOR-em), +0Fh u8 D8h (znacznik)
;   +10h u8 maski planów bloków [8], +18h u16 długość LUT, +1Ah s32 odległość do zasobu palety
;   (0 = brak), +1Eh LUT (wyrównana do parzystej), potem bloki w*h bajtów wierszami (MSB = lewy).
; Piksel: v = plany stałe | suma masek bloków z ustawionym bitem; wynik = OP(cel, LUT[v]).
; Zasób palety: u8 pierwszy indeks, u8 liczba (0 = 256), u16 id (≠ 0), RGB 6-bit.
; Paleta trafia do DAC przy pierwszym rysowaniu, gdy w jej przedziale 32 kolorów było inne id;
; pierwszy indeks 0 = paleta „w locie” (mp_dyn, do 32 kolorów, sloty 128–255).
; Wejście z blit_common (ramka BP, DS:SI = sprite, cel i przycięcie policzone).
; ---------------------------------------------------------------------------------------------
mp_src:
    mov ax, [si+1Ah]
    or ax, [si+1Ch]
    jz .nopal
    call mp_pal
.nopal:
    push cs
    pop es
    mov di, mp_tabs             ; tablice półbajtów dla masek bloków
    xor bx, bx
    mov cl, [si+0Ch]
    xor ch, ch
    mov [L_NBLK], cx
    jcxz .tdone
.tk:
    mov ah, [si+bx+10h]
    xor dl, dl
.tn:
    mov dh, 8
.tb:
    xor al, al
    test dl, dh
    jz .t0
    mov al, ah
.t0:
    stosb
    shr dh, 1
    jnz .tb
    inc dl
    cmp dl, 16
    jb .tn
    inc bx
    loop .tk
.tdone:
    mov ax, [si]
    mul word [si+2]
    mov [L_BLKSZ], ax
    mov ax, [si+18h]
    inc ax
    and al, 0FEh
    add ax, 1Eh
    add ax, si
    mov [L_SXB], ax             ; początek bloku 0
    mov al, [si+0Dh]
    mov [L_K8], al              ; plany stałe
.row:
    push cs
    pop es
    mov di, rowbuf
    mov cx, [L_SW]
    shr cx, 1
    mov al, [L_K8]
    mov ah, al
    rep stosw
    mov si, [L_SPR]
    mov ax, [L_SY]
    mul word [si]
    add ax, [L_SXB]
    xor bx, bx
.blk:
    cmp bx, [L_NBLK]
    jae .apply
    push ax
    push bx
    mov si, ax
    mov ax, bx
    shl ax, 6
    add ax, mp_tabs
    call set_ptab
    mov di, [L_SPR]
    mov cx, [di]
    mov di, rowbuf
    call expand_or
    pop bx
    pop ax
    add ax, [L_BLKSZ]
    inc bx
    jmp .blk
.apply:
    mov bx, [L_SPR]
    add bx, 1Eh                 ; LUT (DS)
    mov si, rowbuf
    add si, [L_SX]
    mov es, [cs:CUR_SEG]
    mov di, [L_DST]
    mov cx, [L_N]
    mov al, [L_OP]
    or al, al
    jnz .a_n
.a_cp0:
    cs lodsb
    xlatb
    stosb
    loop .a_cp0
    jmp .a_next
.a_n:
    cmp al, OP_AND
    je .a_and
    test byte [bx-1Eh+0Eh], 1
    jz .a_n1
.a_key:                         ; nałożenie: LUT[v] ≠ 0 zastępuje cel
    cs lodsb
    xlatb
    or al, al
    jz .a_k0
    mov [es:di], al
.a_k0:
    inc di
    loop .a_key
    jmp .a_next
.a_n1:
    cmp al, OP_OR
    jne .a_n2
.a_or:
    cs lodsb
    xlatb
    or [es:di], al
    inc di
    loop .a_or
    jmp .a_next
.a_n2:
    cmp al, OP_AND
    jne .a_xor
.a_and:
    cs lodsb
    xlatb
    and [es:di], al
    inc di
    loop .a_and
    jmp .a_next
.a_xor:
    cs lodsb
    xlatb
    xor [es:di], al
    inc di
    loop .a_xor
.a_next:
    mov ax, [L_DST]
    add ax, [cs:CUR_STRIDE]
    mov [L_DST], ax
    inc word [L_SY]
    dec word [L_ROWS]
    jz .done
    jmp .row
.done:
    jmp blit_ret

; Paleta sprite'a wieloplanowego: DS:SI = sprite; zachowuje DS, SI.
mp_pal:
    push ds
    push si
    mov dx, ds
    mov ax, dx
    shl ax, 4
    shr dx, 12
    add ax, si
    adc dx, 0
    add ax, [si+1Ah]
    adc dx, [si+1Ch]
    mov si, ax
    and si, 0Fh
    shr ax, 4
    shl dx, 12
    or ax, dx
    mov ds, ax
    cmp byte [si], 0
    je mp_dyn
    mov bl, [si]
    shr bl, 5
    xor bh, bh
    shl bx, 1
    mov ax, [si+2]
    cmp ax, [cs:bx+pal_ids]
    je .ok
    mov [cs:bx+pal_ids], ax
    mov al, [si]
    mov dx, 3C8h
    out dx, al
    inc dx
    mov cl, [si+1]
    xor ch, ch
    or cl, cl
    jnz .cnt
    inc ch
.cnt:
    mov ax, cx
    shl cx, 1
    add cx, ax
    add si, 4
    cld
    rep outsb
.ok:
    pop si
    pop ds
    ret

; Paleta „w locie” (pierwszy indeks 0): jeden z 4 slotów 128 + 32k, wspólny dla zasobów o tym samym
; id, inaczej najdawniej używany. LUT sprite'a (wpisy od 1) przesuwana do slotu; +0Eh bity 4–7 =
; slot + 1, dla którego LUT jest teraz policzona (importer zapisuje 1 = slot 0, kolory 128–159).
mp_dyn:
    mov ax, [si+2]
    inc word [cs:dyn_clock]
    xor bx, bx
.f:
    cmp ax, [cs:bx+dyn_ids]
    je .hit
    add bx, 2
    cmp bx, 8
    jb .f
    xor bx, bx                  ; wolny slot albo najdawniej używany
    xor dx, dx
    xor di, di
.l:
    cmp word [cs:di+dyn_ids], 0
    je .take
    mov cx, [cs:dyn_clock]
    sub cx, [cs:di+dyn_age]
    cmp cx, dx
    jb .l1
    mov dx, cx
    mov bx, di
.l1:
    add di, 2
    cmp di, 8
    jb .l
    cmp word [cs:CUR_SEG], 0A000h
    je .prog
    ; Wyparcie przy rysowaniu poza ekranem (nowy ekran w buforze): na ekranie jest jeszcze stary obraz
    ; w kolorach tego slotu, więc kopia palety czeka na pierwsze rysowanie na ekranie (dyn_flush).
    ; Kopia, nie wskaźnik: gra zwalnia archiwum zaraz po narysowaniu. Miejsce na kopię ma każdy slot –
    ; menu po stacji benzynowej wypiera trzy-cztery sloty naraz (przy dwóch miejscach trzecie wyparcie
    ; szło od razu do DAC i przekolorowywało stację do przenikania).
    mov [cs:bx+dyn_ids], ax
    mov di, bx
    shr di, 1
    mov cl, [si+1]
    mov [cs:di+dyn_pend], cl
    push es
    push cs
    pop es
    xor ch, ch
    mov ax, cx
    shl cx, 1
    add cx, ax                  ; bajty RGB
    mov ax, 48
    mul bx                      ; 96 × slot (BX = 2k)
    mov di, ax
    add di, dyn_shadow
    add si, 4
    cld
    rep movsb
    pop es
    jmp .hit
.take:
    mov bx, di
.prog:
    mov [cs:bx+dyn_ids], ax
    mov di, bx                  ; programowany od razu: odroczona kopia tego slotu nieaktualna
    shr di, 1
    mov byte [cs:di+dyn_pend], 0
    mov al, bl
    shl al, 4
    add al, 80h                 ; 128 + 32k (BX = 2k)
    mov dx, 3C8h
    out dx, al
    inc dx
    mov cl, [si+1]
    xor ch, ch
    mov ax, cx
    shl cx, 1
    add cx, ax
    add si, 4
    cld
    rep outsb
.hit:
    mov ax, [cs:dyn_clock]
    mov [cs:bx+dyn_age], ax
    mov dl, bl
    shr dl, 1
    inc dl                      ; nowy kod slotu
    pop si
    pop ds                      ; DS:SI = sprite
    push ds
    push si
    mov al, [si+0Eh]
    mov ah, al
    shr ah, 4
    cmp ah, dl
    je .done
    and al, 0Fh
    mov cl, dl
    shl cl, 4
    or al, cl
    mov [si+0Eh], al
    sub dl, ah
    shl dl, 5                   ; przesunięcie LUT = 32 × różnica slotów
    mov cx, [si+18h]
    dec cx
    jle .done
    lea bx, [si+1Fh]
.r:
    add [bx], dl
    inc bx
    loop .r
.done:
    pop si
    pop ds
    ret

; Odroczone palety „w locie” do DAC (kopie w dyn_shadow); wywołanie przed rysowaniem na ekranie.
; Zachowuje rejestry.
dyn_flush:
    cmp word [cs:dyn_pend], 0
    jne .go
    cmp word [cs:dyn_pend+2], 0
    jne .go
    ret
.go:
    pusha
    push ds
    push cs
    pop ds
    xor bx, bx
    mov si, dyn_shadow
    cld
.e:
    mov cl, [bx+dyn_pend]
    or cl, cl
    jz .n
    mov byte [bx+dyn_pend], 0
    mov al, bl
    shl al, 5
    add al, 80h                 ; 128 + 32k
    mov dx, 3C8h
    out dx, al
    inc dx
    xor ch, ch
    mov ax, cx
    shl cx, 1
    add cx, ax
    push si
    rep outsb
    pop si
.n:
    add si, 96
    inc bx
    cmp bx, 4
    jb .e
    pop ds
    popa
    ret

; gfx_scroll_window na ekranie: najpierw odroczone palety. car_slide (salon) rysuje nowe auto w buforze
; (wyparty slot czeka w dyn_shadow), a potem wsuwa je na ekran przewijaniem – bez tego auto wjeżdżało
; w kolorach wypartej palety aż do blitu tabeli `stat` po przewinięciu. Wyparty slot nie jest wtedy
; na ekranie (tło `blue` i wyjeżdżające auto są rysowane najpóźniej, LRU ich nie wybiera).
h_scroll_flush:
    cmp word [cs:CUR_SEG], 0A000h
    jne .go
    call dyn_flush
.go:
    jmp h_scroll_window

pal_ids:    times 8 dw 0        ; id palety programowanej w przedziale 32 kolorów
dyn_ids:    times 4 dw 0        ; id palet w slotach „w locie” (zerowane razem z pal_ids)
dyn_age:    times 4 dw 0
dyn_clock:  dw 0
dyn_pend:   db 0, 0, 0, 0       ; odroczona kopia slotu k: liczba kolorów (0 = brak)
mp_tabs:    times 8*64 db 0     ; tablice półbajtów dla masek bloków (expand_or)

; ---------------------------------------------------------------------------------------------
; Start (pierwsze h_init, jeszcze tryb tekstowy): nagłówek, wykrycie Sound Blastera (snd_init)
; i OPL2 (opl_detect) – od razu, nie przy pierwszym dźwięku – i co gra wybrała. Przełącznik /S
; w linii poleceń (TD2VGA /S) = sam głośniczek: Sound Blaster i OPL oznaczone jako brak, wszystko
; jak w oryginale. Napis czeka ok. 2 s (tiki BIOS) albo do klawisza.
; ---------------------------------------------------------------------------------------------
banner:
    cmp byte [cs:ban_done], 0
    jne .r
    mov byte [cs:ban_done], 1
    pusha
    push ds
    push es
    mov ah, 62h
    int 21h                     ; BX = PSP
    mov es, bx
    mov cl, [es:80h]
    xor ch, ch
    mov di, 81h
.sw:
    jcxz .det
    dec cx
    mov al, [es:di]
    inc di
    cmp al, '/'
    jne .sw
    mov al, [es:di]
    or al, 20h
    cmp al, 's'
    jne .sw
    mov byte [cs:snd_st], 0FFh  ; bez Sound Blastera
    mov byte [cs:opl_ok], 2     ; bez OPL
    mov word [cs:ban_nop], ban_off
.det:
    call snd_init               ; tylko sprawdzenie: wynik do napisu, potem karta zwolniona (snd_off,
    mov al, [cs:snd_st]         ; snd_st = 0) - podpięcie IRQ 7 jak dawniej przy pierwszym dźwięku,
    mov [cs:ban_sbr], al        ; gdy gra ustawi już DS (wcześniejsze podpięcie wieszało intro)
    call snd_off
    cmp byte [cs:opl_ok], 0
    jne .p
    call opl_detect
.p:
    push cs
    pop ds
    call .dash
    mov dx, ban_title
    call .say
    call .dash
    mov dx, ban_sb
    call .say
    mov al, [ban_sbr]
    call .yn
    mov dx, ban_opl
    call .say
    mov al, [opl_ok]
    call .yn
    mov ax, 40h
    mov es, ax
    mov bx, [es:6Ch]
.w:
    mov ah, 1
    int 16h
    jnz .k
    mov ax, [es:6Ch]
    sub ax, bx
    cmp ax, 36                  ; ok. 2 s
    jb .w
    jmp short .e
.k:
    xor ah, ah
    int 16h
.e:
    pop es
    pop ds
    popa
.r:
    ret
.yn:                            ; AL = 1: jest
    mov dx, ban_yes
    cmp al, 1
    je .say
    mov dx, [ban_nop]
.say:
    mov ah, 9
    int 21h
    ret
.dash:                          ; 80 znaków – kursor sam przechodzi do następnego wiersza
    mov cx, 80
.d1:
    mov dl, '-'
    mov ah, 2
    int 21h
    loop .d1
    ret
ban_done:   db 0
ban_sbr:    db 0FFh             ; wynik wykrycia Sound Blastera dla napisu (1 = jest)
ban_nop:    dw ban_no

; =============================================================================================
; Linie (06c9:8582 kolor, 06c9:c984 OR)
; =============================================================================================
section s_line start=08585h vstart=08585h

h_draw_line:
    xor cl, cl
    jmp line_common
h_draw_line_or:
    mov cl, 1

%define LN_OR    bp-8
%define LN_CX0   bp-10
%define LN_CX1   bp-12
%define LN_CY0   bp-14
%define LN_CY1   bp-16
%define LN_SFRAC bp-18
%define LN_SINT  bp-20
%define LN_F     bp-22
%define LN_COL   bp-24
%define LN_AL    bp-26
%define LN_AH    bp-28

; argumenty: [bp+6] x0, [bp+8] y0, [bp+10] x1, [bp+12] y1, [bp+14] kolor
line_common:
    push bp
    mov bp, sp
    push si
    push di
    push ds
    sub sp, 22
    xor ch, ch
    mov [LN_OR], cx
    mov ax, [cs:CUR_X0]
    shl ax, 3
    mov [LN_CX0], ax
    mov ax, [cs:CUR_X1]
    shl ax, 3
    mov [LN_CX1], ax
    mov ax, [cs:CUR_Y0]
    mov [LN_CY0], ax
    mov ax, [cs:CUR_Y1]
    mov [LN_CY1], ax
    mov al, [bp+14]
    and al, 0Fh
    mov [LN_COL], al
    mov [cs:fillcol], al
    mov es, [cs:CUR_SEG]
    mov ax, [bp+8]
    cmp ax, [bp+12]
    jne .not_h
    ; --- pozioma ---
    cmp ax, [LN_CY0]
    jl .ret1
    cmp ax, [LN_CY1]
    jge .ret1
    mov cx, [bp+10]
    sub cx, [bp+6]
    jns .hp
    neg cx
    mov bx, [bp+10]
    jmp .h1
.hp:
    mov bx, [bp+6]
.h1:
    inc cx
    cmp bx, [LN_CX0]
    jge .h2
    mov dx, cx
    add dx, bx
    cmp dx, [LN_CX0]
    jle .ret1
    mov cx, dx
    sub cx, [LN_CX0]
    mov bx, [LN_CX0]
.h2:
    cmp bx, [LN_CX1]
    jge .ret1
    mov dx, cx
    add dx, bx
    cmp dx, [LN_CX1]
    jle .h3
    mov cx, [LN_CX1]
    sub cx, bx
.h3:
    mov ax, bx
    mov dx, [bp+8]
    mov bx, 1
    call fill_body
.ret1:
    jmp .ret
.not_h:
    mov ax, [bp+6]
    cmp ax, [bp+10]
    jne .gen
    ; --- pionowa ---
    cmp ax, [LN_CX0]
    jl .ret1
    cmp ax, [LN_CX1]
    jge .ret1
    mov cx, [bp+12]
    mov si, [bp+8]
    cmp cx, si
    jge .vp
    xchg cx, si                 ; si = y1, cx = y0
.vp:
    sub cx, si
    inc cx
    cmp si, [LN_CY0]
    jge .v2
    mov dx, cx
    add dx, si
    cmp dx, [LN_CY0]
    jle .ret1
    mov cx, dx
    sub cx, [LN_CY0]
    mov si, [LN_CY0]
.v2:
    cmp si, [LN_CY1]
    jge .ret1
    mov dx, cx
    add dx, si
    cmp dx, [LN_CY1]
    jle .v3
    mov cx, [LN_CY1]
    sub cx, si
.v3:
    mov bx, cx
    mov cx, 1
    mov dx, si
    mov ax, [bp+6]
    call fill_body
    jmp .ret
    ; --- ogólna ---
.gen:
    xor ax, ax
    mov [LN_F], ax
    mov [LN_AL], ax
    mov [LN_AH], ax
    mov bx, [bp+10]
    sub bx, [bp+6]
    jns .g1
    neg bx
    mov byte [LN_AL], 1
.g1:
    inc bx
    mov cx, [bp+12]
    sub cx, [bp+8]
    jns .g2
    neg cx
    mov byte [LN_AH], 1
.g2:
    inc cx
    cmp bx, cx
    jge .xmaj
    jmp .ymaj
.xmaj:
    cmp byte [LN_AL], 0
    je .xa
    mov si, [bp+10]
    mov di, [bp+12]
    xor byte [LN_AH], 1
    jmp .xb
.xa:
    mov si, [bp+6]
    mov di, [bp+8]
.xb:
    cmp bx, cx
    jne .xdiv
    mov word [LN_SFRAC], 0
    mov word [LN_SINT], 1
    cmp byte [LN_AH], 0
    je .xs
    mov word [LN_SINT], 0FFFFh
    jmp .xs
.xdiv:
    mov dx, cx
    xor ax, ax
    div bx
    mov [LN_SFRAC], ax
    mov cx, bx
    mov word [LN_SINT], 0
    cmp byte [LN_AH], 0
    je .xs
    mov word [LN_SINT], 0FFFFh
    mov word [LN_F], 0FFFFh
    neg word [LN_SFRAC]
.xs:
    cmp di, [LN_CY0]
    jl .xsn
    cmp di, [LN_CY1]
    jge .xsn
    cmp si, [LN_CX0]
    jl .xsn
    cmp si, [LN_CX1]
    jge .ret
    jmp .xd
.xsn:
    inc si
    mov ax, [LN_SFRAC]
    add [LN_F], ax
    adc di, [LN_SINT]
    dec cx
    jz .ret
    jmp .xs
.xd:
    cmp di, [LN_CY0]
    jl .ret
    cmp di, [LN_CY1]
    jge .ret
    cmp si, [LN_CX1]
    jge .ret
    call line_plot
    inc si
    mov ax, [LN_SFRAC]
    add [LN_F], ax
    adc di, [LN_SINT]
    dec cx
    jnz .xd
    jmp .ret
.ymaj:
    cmp byte [LN_AH], 0
    je .ya
    mov si, [bp+10]
    mov di, [bp+12]
    xor byte [LN_AL], 1
    jmp .yb
.ya:
    mov si, [bp+6]
    mov di, [bp+8]
.yb:
    mov dx, bx
    xor ax, ax
    div cx
    mov [LN_SFRAC], ax
    mov word [LN_SINT], 0
    cmp byte [LN_AL], 0
    je .ys
    mov word [LN_SINT], 0FFFFh
    mov word [LN_F], 0FFFFh
    neg word [LN_SFRAC]
.ys:
    cmp si, [LN_CX0]
    jl .ysn
    cmp si, [LN_CX1]
    jge .ysn
    cmp di, [LN_CY0]
    jl .ysn
    cmp di, [LN_CY1]
    jge .ret
    jmp .yd
.ysn:
    inc di
    mov ax, [LN_SFRAC]
    add [LN_F], ax
    adc si, [LN_SINT]
    dec cx
    jz .ret
    jmp .ys
.yd:
    cmp di, [LN_CY1]
    jge .ret
    cmp si, [LN_CX0]
    jl .ret
    cmp si, [LN_CX1]
    jge .ret
    call line_plot
    inc di
    mov ax, [LN_SFRAC]
    add [LN_F], ax
    adc si, [LN_SINT]
    dec cx
    jnz .yd
.ret:
    lea sp, [bp-6]
    pop ds
    pop di
    pop si
    pop bp
    retf

; punkt linii: SI = x, DI = y (w clipie), ES = cel
line_plot:
    mov bx, di
    shl bx, 1
    add bx, [cs:CUR_ROWTAB]
    mov bx, [cs:bx]
    add bx, si
    mov al, [LN_COL]
    cmp byte [LN_OR], 0
    jne .or
    mov [es:bx], al
    ret
.or:                            ; ekran: OR kolorem; bufor: OR 15 (jak w grze)
    cmp word [cs:CUR_SEG], 0A000h
    je .ors
    mov al, 0Fh
.ors:
    or [es:bx], al
    ret

; =============================================================================================
; Bufory, zrzuty ekranu, przewijanie, przenikanie
; =============================================================================================

; draw_ground_front (0B0D): raz na klatkę tablica parzystości pasa jezdni dla każdego wiersza
; ekranu (jak build_spans_front 05F8: wiersz drogi i (i = 1..59, głębokość i+4) obejmuje wiersze
; ekranu row_sy[i] .. row_clip[i-1]-1, jeśli widoczny), pas = ((player_pos_hi + i) >> BAND_SHIFT) & 1.
%define ROW_SY    106Ch
%define ROW_CLIP  10E4h
%define PLAYER_HI 52CAh
%define BAND_SHIFT 2                ; pas = 4 jednostki drogi (~50 stóp), jak na zrzucie z Amigi
h_ground:
    cmp byte [cs:band_on], 0
    je .go
    push ax
    push bx
    push cx
    push dx
    push si
    push di
    push es
    push cs
    pop es
    cld
    mov ax, [PLAYER_HI]            ; wiersze pod najbliższym rzędem: pas rzędu 0
%if BAND_SHIFT
    shr ax, BAND_SHIFT
%endif
    and al, 1
    mov di, bandpar
    mov cx, 92
    rep stosb
    xor bx, bx                     ; bp z oryginału: ostatni rząd widoczny albo pominięty
    mov si, 2
.row:
    mov ax, [si+ROW_SY]
    cmp ax, [bx+ROW_SY]
    je .next
    mov cx, ax
    sub cx, [si+ROW_CLIP-2]        ; n = y - row_clip[i-1]
    jge .vis
    neg cx                         ; widoczne: y .. y+n-1
    mov di, ax
    cmp di, 92
    jae .vis
    add ax, cx
    cmp ax, 92
    jbe .cnt
    mov cx, 92
    sub cx, di
.cnt:
    mov ax, si
    shr ax, 1
    add ax, [PLAYER_HI]
%if BAND_SHIFT
    shr ax, BAND_SHIFT
%endif
    and al, 1
    add di, bandpar
    rep stosb
.vis:
    mov bx, si
.next:
    add si, 2
    cmp si, 78h
    jne .row
    pop es
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
.go:
    mov es, [09B8h]
    jmp near 0B11h


band_on:  db 0
band_road: db 0, 0                 ; kolory jezdni dla pasa 0 i 1 (DAC)
band_sh:  db 0, 0                  ; pobocza
bandpar:  times 92 db 0            ; pas (0/1) każdego wiersza widoku z przodu
; znacznik kierownicy (zamiast DS:2F7C): 16x4 pikseli 8bpp (tu z s_buf2, by zmieścić rowbuf 400 B)
marker_spr: dw 2, 4, 0, 0, 0, 0
            dw 0, CHUNKY_PM
            times 64 db 0

; ---------------------------------------------------------------------------------------------
; IRQ Sound Blastera (prawdziwy sprzęt: zworka 2/3/5/7, BLASTER bywa inny niż w DOSBoksie). Bez tego
; karta na innym IRQ grała pierwszy blok, a gra czekała na przerwanie końca w nieskończoność.
; Test: jeden cichy bajt przez DMA przy zamaskowanych liniach 3, 5, 7, 9, 10 i odczyt rejestrów żądań
; (IRR) obu 8259 – linie, które były w górze już przed testem (np. port drukarki), nie liczą się.
; -> AL = IRQ albo 0; zachowuje BX, SI, DI
sb_irqdet:
    push bx
    push si
    cli
    in al, 21h
    mov ah, al
    or al, 0A8h
    out 21h, al
    in al, 0A1h
    push ax                     ; AH = maska główna, AL = podrzędna
    or al, 06h
    out 0A1h, al
    call .irr
    not ax
    and ax, 06A8h
    mov si, ax                  ; linie jeszcze nie w górze
    mov bx, snd_sil
    mov cx, 1
    call play_cs
    xor cx, cx
.p:
    call .irr
    and ax, si
    loopz .p
    xchg ax, bx
    mov dx, SB_BASE + 0Eh
    in al, dx                   ; potwierdzenie DSP: linia opada
    mov byte [cs:snd_busy], 0
    pop ax
    out 0A1h, al
    mov al, ah
    out 21h, al
    sti
    xor ax, ax
    or bx, bx
    jz .x
.s:
    shr bx, 1
    jc .x
    inc ax
    jmp .s
.x:
    pop si
    pop bx
    ret
.irr:                           ; AL = IRR głównego, AH = podrzędnego
    mov al, 0Ah
    out 0A0h, al
    in al, 0A0h
    mov ah, al
    mov al, 0Ah
    out 20h, al
    in al, 20h
    ret




section s_buf start=0BB0Bh vstart=0BB0Bh

; gfx_create_buffer(width_px, h, plane_mask) -> DX:AX deskryptor (CS). Ramka jak w oryginale
; ([bp-2] = DS), bo przy braku miejsca skaczemy do oryginalnego fatal() pod 06c9:b25d.
h_create_buffer:
    push bp
    mov bp, sp
    push ds
    push si
    push di
    sub sp, 0Ch
    mov ax, [bp+6]
    mul word [bp+8]
    add ax, 10h
    shr ax, 4
    inc ax
    push ax
    mov ax, S_WINDOW
    push ax
    push cs
    call RESERVEMEM
    add sp, 4
    mov ds, dx
    mov [bp-8], dx
    mov ax, [bp+6]
    shr ax, 3
    mov [0], ax
    mov ax, [bp+8]
    mov [2], ax
    xor ax, ax
    mov [4], ax
    mov [6], ax
    mov [8], ax
    mov [0Ah], ax
    mov [0Ch], ax
    mov word [0Eh], CHUNKY_PM
    mov bx, [cs:POOL_TOP]
    mov ax, [bp+8]
    add ax, 0Dh
    shl ax, 1
    add ax, bx
    cmp ax, POOL_END
    jb .ok
    jmp FATAL_ROWS
.ok:
    mov [cs:POOL_TOP], ax
    mov word [cs:bx], 0
    mov [cs:bx+2], dx
    mov [cs:bx+4], dx
    mov [cs:bx+6], dx
    mov [cs:bx+8], dx
    lea ax, [bx+1Ah]
    mov [cs:bx+0Ah], ax
    mov word [cs:bx+0Ch], 0
    mov ax, [bp+6]
    mov [cs:bx+18h], ax
    mov [cs:bx+14h], ax
    shr ax, 3
    mov [cs:bx+0Eh], ax
    mov word [cs:bx+10h], 0
    mov ax, [bp+8]
    mov [cs:bx+12h], ax
    mov word [cs:bx+16h], 0
    mov cx, [bp+8]
    mov ax, 10h
    lea si, [bx+1Ah]
.rt:
    mov [cs:si], ax
    add si, 2
    add ax, [bp+6]
    loop .rt
    mov dx, cs
    mov ax, bx
    add sp, 0Ch
    pop di
    pop si
    pop ds
    pop bp
    retf

; gfx_grab_screen(sx, sy, dx, dy, w_px, h): ekran -> bieżący cel (x wyrównane do 8)
h_grab_screen:
    push bp
    mov bp, sp
    push si
    push di
    push ds
    mov ax, [bp+8]
    mov cx, 320
    mul cx
    mov si, [bp+6]
    and si, 0FFF8h
    add si, ax
    mov bx, [bp+12]
    shl bx, 1
    add bx, [cs:CUR_ROWTAB]
    mov di, [cs:bx]
    mov ax, [bp+10]
    and ax, 0FFF8h
    add di, ax
    mov es, [cs:CUR_SEG]
    mov ax, 0A000h
    mov ds, ax
    mov bx, [bp+14]
    sar bx, 3
    shl bx, 3                   ; szerokość w pikselach (wielokrotność 8)
    mov dx, [bp+16]             ; wiersze (co najmniej 1, jak dec/jg w oryginale)
    cld
.r:
    mov cx, bx
    push si
    push di
    rep movsb
    pop di
    pop si
    add si, 320
    add di, [cs:CUR_STRIDE]
    dec dx
    jg .r
    pop ds
    pop di
    pop si
    pop bp
    retf

; grab_into_sprite_hot / raw / own: bieżący cel -> piksele sprite'a
h_grab_hot:
    push bp
    mov bp, sp
    les bx, [bp+6]
    mov ax, [bp+10]
    sub ax, [es:bx+4]
    mov dx, [bp+12]
    sub dx, [es:bx+6]
    jmp grab_body
h_grab_raw:
    push bp
    mov bp, sp
    les bx, [bp+6]
    mov ax, [bp+10]
    mov dx, [bp+12]
    mov [es:bx+8], ax
    mov [es:bx+0Ah], dx
    jmp grab_body
h_grab_own:
    push bp
    mov bp, sp
    les bx, [bp+6]
    mov ax, [es:bx+8]
    and ax, 0FFF8h
    mov dx, [es:bx+0Ah]
; AX = px, DX = py, ES:BX = sprite
grab_body:
    push si
    push di
    push ds
    and ax, 0FFF8h
    mov si, dx
    shl si, 1
    add si, [cs:CUR_ROWTAB]
    mov si, [cs:si]
    add si, ax                  ; źródło w bieżącym celu
    mov di, bx
    add di, 10h
    mov cx, [es:bx]
    shl cx, 3                   ; szerokość w pikselach
    mov dx, [es:bx+2]           ; wiersze
    cmp word [es:bx+0Eh], CHUNKY_PM
    jne grab_planar
    mov ds, [cs:CUR_SEG]
    cld
.r:
    push cx
    push si
    rep movsb
    pop si
    pop cx
    add si, [cs:CUR_STRIDE]
    dec dx
    jg .r
grab_ret:
    pop ds
    pop di
    pop si
    pop bp
    retf

; sprite planarny: dla bloku k bit najniższego planu z maski pm[k]&15 (pady jak w grze)
grab_planar:
    mov ds, [cs:CUR_SEG]
    mov [cs:gp_src], si
    mov [cs:gp_spr], bx
    mov [cs:gp_rows], dx
    mov [cs:gp_k], word 0
.blk:
    mov bx, [cs:gp_spr]
    add bx, [cs:gp_k]
    mov al, [es:bx+0Ch]
    and al, 0Fh
    jz .skip
    xor ah, ah
    mov bx, ax
    mov cl, [cs:bx+lowbit]      ; maska najniższego bitu
    mov si, [cs:gp_src]
    mov dx, [cs:gp_rows]
.row:
    push si
    mov bx, [cs:gp_spr]
    mov bx, [es:bx]             ; w bajtów
.byte:
    mov ch, 8
    xor ah, ah
.px:
    lodsb
    shl ah, 1
    test al, cl
    jz .z
    or ah, 1
.z:
    dec ch
    jnz .px
    mov [es:di], ah
    inc di
    dec bx
    jnz .byte
    pop si
    add si, [cs:CUR_STRIDE]
    dec dx
    jg .row
.skip:
    mov bx, [cs:gp_spr]
    mov al, [es:bx+0Fh]
    shr al, 4
    xor ah, ah
    add di, ax
    inc word [cs:gp_k]
    cmp word [cs:gp_k], 4
    jb .blk
    jmp grab_ret

; gfx_scroll_window(x, y, w_bajtów, h, krok, soff, sseg, srow): wiersze w górę o krok (w bajtach
; planarnych; 8 px na bajt) i jeden wiersz sprite'a na końcu
h_scroll_window:
    push bp
    mov bp, sp
    push si
    push di
    push ds
    mov bx, [bp+8]
    shl bx, 1
    add bx, [cs:CUR_ROWTAB]
    mov di, [cs:bx]
    mov ax, [bp+6]
    and ax, 0FFF8h
    add di, ax
    mov ax, [bp+14]
    shl ax, 3
    mov [cs:sc_step], ax
    mov si, di
    add si, ax
    mov es, [cs:CUR_SEG]
    mov ds, [cs:CUR_SEG]
    mov bx, [bp+10]
    shl bx, 3                   ; szerokość w pikselach
    mov dx, [bp+12]
    cld
.r:
    push si
    push di
    mov cx, bx
    rep movsb
    pop di
    pop si
    add si, [cs:sc_step]
    add di, [cs:sc_step]
    dec dx
    jg .r
    cmp word [bp+18], 0
    je .ret
    ; wiersz srow sprite'a (szerokość jak okno) -> ES:DI
    lds si, [bp+16]
    cmp word [si+0Eh], CHUNKY_PM
    jne .planar
    mov al, [bp+20]
    mul byte [bp+10]            ; jak oryginał: srow * szerokość okna
    shl ax, 3
    add si, ax
    add si, 10h
    mov cx, bx
    rep movsb
    jmp .ret
.planar:
    push di
    push es
    push cs
    pop es
    mov di, rowbuf
    mov cx, bx
    shr cx, 1
    xor ax, ax
    rep stosw
    mov al, [si+2]
    mul byte [si]
    mov cl, [si+0Fh]
    shr cl, 4
    xor ch, ch
    add ax, cx
    mov [cs:sc_bsz], ax
    mov al, [bp+20]
    mul byte [bp+10]
    add ax, 10h
    add ax, si
    mov [cs:sc_src], ax
    mov [cs:sc_spr], si
    mov byte [cs:sc_w], 0
    mov word [cs:sc_k], 0
.blk:
    mov si, [cs:sc_spr]
    add si, [cs:sc_k]
    mov dl, [si+0Ch]
    and dl, 0Fh
    jz .blkdone
    or [cs:sc_w], dl
    mov al, dl
    xor ah, ah
    shl ax, 6
    add ax, ptab_static
    call set_ptab
    mov si, [cs:sc_src]
    mov di, rowbuf
    mov cx, [bp+10]
    call expand_or
    mov ax, [cs:sc_bsz]
    add [cs:sc_src], ax
    inc word [cs:sc_k]
    cmp word [cs:sc_k], 4
    jb .blk
.blkdone:
    pop es
    pop di
    push cs
    pop ds
    mov si, rowbuf
    mov dl, [cs:sc_w]
    mov dh, dl
    not dh
    and dh, 0Fh
    cmp dl, 0Fh
    je .keep
    or dh, 0F0h
.keep:
    mov cx, [bp+10]             ; BX zniszczony przez expand_or
    shl cx, 3
.px:
    lodsb
    mov ah, [es:di]
    and ah, dh
    or al, ah
    stosb
    loop .px
.ret:
    pop ds
    pop di
    pop si
    pop bp
    retf

;
; ---------------------------------------------------------------------------------------------
; Etap 3: muzyka na OPL2 (AdLib / Sound Blaster, port 388h)
; music_play (758A) i music_tick (75EA) przechwycone: gdy jest OPL, a SONGS.BIN ma od 300h nagłówek
; „OPL\x1A” (td2edit/music/opl.py), gra strumień zapisów rejestrów zamiast głośniczka. Bez OPL albo
; bez nagłówka – oryginalny odtwarzacz. Wyłączenie zegara gry / wyjście z gry wycisza OPL.
; Strumień: 01..7F n par (rejestr, wartość); 80..FD koniec tiku + (c - 80h) tików przerwy;
; FE koniec; FF powrót do offsetu z nagłówka utworu.
; ---------------------------------------------------------------------------------------------
%define OPLB      300h
%define SND_EN    5EFBh             ; bit 0 dźwięk, bit 1 muzyka
%define SND_BUSY  5EFCh
%define MUS_START 65D2h

h_music_play:
    push bp
    mov bp, sp
    cmp byte [SND_EN], 3
    jne .orig
    cmp byte [cs:opl_ok], 0
    jne .det
    call opl_detect
.det:
    call opl_stop
    cmp byte [cs:opl_ok], 1
    jne .orig
    les bx, [bp+6]
    cmp word [es:OPLB], 504Fh       ; "OP"
    jne .orig
    cmp word [es:OPLB+2], 1A4Ch     ; "L", 1Ah
    jne .orig
    mov ax, [bp+10]
    cmp ax, [es:OPLB+4]
    jae .orig
    shl ax, 1
    mov bx, ax
    mov bx, [es:bx+OPLB+6]
    cli
    mov ax, [es:bx]
    mov [cs:opl_loop], ax
    add bx, 2
    mov [cs:opl_ptr], bx
    mov [cs:opl_seg], es
    mov word [cs:opl_wait], 0
    mov byte [cs:opl_on], 1
    mov byte [SND_BUSY], 1
    mov byte [MUS_START], 0
    sti
    pop bp
    retf
.orig:
    jmp near 758Dh                  ; dalej oryginał (po push bp / mov bp, sp)

h_music_tick:
    cmp byte [cs:opl_on], 0
    jne .opl
    cmp byte [SND_EN], 3            ; przeniesione z 75EA
    jmp near 75EFh
.opl:
    cmp byte [cs:opl_on], 1
    jne .mute                       ; 2: wyciszona przez zmianę zegara, czeka na music_play
    cmp byte [SND_EN], 3
    jne .halt
    cmp word [cs:opl_wait], 0
    je .run
    dec word [cs:opl_wait]
    retf
.halt:
    call opl_stop
    mov byte [SND_BUSY], 0
.mute:
    retf
.run:
    push es
    push si
    push cx
    push dx
    cld
    les si, [cs:opl_ptr]
.next:
    es lodsb
    cmp al, 80h
    jae .cmd
    mov cl, al
    xor ch, ch
.w:
    es lodsw
    call opl_w
    loop .w
    jmp .next
.cmd:
    cmp al, 0FEh
    jae .end
    sub al, 80h
    xor ah, ah
    mov [cs:opl_wait], ax
    mov [cs:opl_ptr], si
.out:
    pop dx
    pop cx
    pop si
    pop es
    retf
.end:
    je .stop
    mov si, [cs:opl_loop]
    or si, si
    jnz .next
.stop:
    call opl_stop
    mov byte [SND_BUSY], 0
    jmp .out

; timer_install_common (6099, ogon z DX = dzielnik) i timer_restore (610A): najpierw cisza na OPL.
; Strumień przechodzi w stan 2 (wyciszony): po powrocie music_tick na listę nie wraca do starego
; odtwarzacza głośniczka (jego zmienne nie były ustawione), tylko czeka na music_play.
h_timer_common:
    call opl_mute
    cli
    mov word [5F12h], 0
    jmp near 60A0h
h_timer_restore:
    call opl_mute
    call snd_off
    xor ax, ax
    mov es, ax
    jmp near 610Eh

; AL = rejestr, AH = wartość (opóźnienia jak w AdLib SDK: 6 i 35 odczytów portu); zachowuje AX
opl_w:
    push ax
    push cx
    push dx
    mov dx, 388h
    out dx, al
    mov cx, 6
.a:
    in al, dx
    loop .a
    inc dx
    mov al, ah
    out dx, al
    dec dx
    mov cx, 35
.b:
    in al, dx
    loop .b
    pop dx
    pop cx
    pop ax
    ret

; opl_mute: strumień (jeśli grał) w stan 2; opl_stop: strumień zatrzymany (0).
; Obie puszczają klawisze 9 kanałów; pozostałe rejestry zachowane.
opl_mute:
    cmp byte [cs:opl_on], 0
    je opl_keyoff
    mov byte [cs:opl_on], 2
    jmp opl_keyoff
opl_stop:
    mov byte [cs:opl_on], 0
opl_keyoff:
    cmp byte [cs:opl_ok], 1
    jne .r
    push ax
    push cx
    mov cx, 9
    mov ax, 00B0h
.k:
    call opl_w
    inc al
    loop .k
    pop cx
    pop ax
.r:
    ret

; wykrycie jak w AdLib SDK (licznik 1 zgłasza przepełnienie), potem wyzerowanie rejestrów
opl_detect:
    push ax
    push bx
    push cx
    push dx
    mov byte [cs:opl_ok], 2
    mov ax, 6004h
    call opl_w
    mov ax, 8004h
    call opl_w
    mov dx, 388h
    in al, dx
    mov bl, al
    mov ax, 0FF02h
    call opl_w
    mov ax, 2104h
    call opl_w
    mov cx, 200
.t:
    in al, dx
    loop .t
    mov bh, al
    mov ax, 6004h
    call opl_w
    mov ax, 8004h
    call opl_w
    and bx, 0E0E0h
    cmp bx, 0C000h
    jne .no
    mov byte [cs:opl_ok], 1
    mov ax, 0001h
.z:
    call opl_w
    inc al
    cmp al, 0F6h
    jb .z
    mov ax, 2001h                   ; wybór kształtu fali włączony
    call opl_w
.no:
    pop dx
    pop cx
    pop bx
    pop ax
    ret

opl_ok:   db 0                      ; 0 nie sprawdzano, 1 jest, 2 brak
opl_on:   db 0                      ; 0 nie gra, 1 gra, 2 wyciszona (zmiana zegara)
opl_wait: dw 0
opl_ptr:  dw 0
opl_seg:  dw 0
opl_loop: dw 0

;
; ---------------------------------------------------------------------------------------------
; Wyścig w 256 kolorach (etap 2c): paleta etapu z Amigi i mapa kolorów widoku
; Wygenerowany <SCN>n.DAT (td2edit/vga/race.py) ma pod DAT+1D80h (DS:51EAh) ogon: "VGA2",
; mapa[16] (kolor EGA -> indeks DAC), 32 × RGB 6-bit dla DAC 96–127, jezdnia[2], pobocze[2]
; (kolory pasów, h_ground; "VGA1" – bez pasów). Mapa działa w span_fill,
; znacznikach pasów i w fill do bufora widoku albo lusterka; bez ogona – tożsamość.
; ---------------------------------------------------------------------------------------------
%define VTAIL     51EAh
%define VIEW_DESC 09B2h            ; far ptr deskryptora bufora widoku (deskryptor w CS)
%define MIRR_DESC 2A20h            ; to samo dla lusterka
%define VPAL_BASE 96

; z 1CB1: kopiuje 5 słów kolorów jak oryginał, potem paleta i mapa etapu; zachowuje BX, SI, DI
stage_cols:
    mov ax, [378Ch]
    mov [534Ah], ax
    mov ax, [3790h]
    mov [534Ch], ax
    mov ax, [3794h]
    mov [534Eh], ax
    mov ax, [3798h]
    mov [5350h], ax
    mov ax, [379Ch]
    mov [5352h], ax
    push bx
    push si
    push di
    push es
    push cs
    pop es
    mov byte [cs:vmap_on], 0
    mov byte [cs:band_on], 0
    mov di, vtab
    cld
    cmp word [VTAIL], 4756h        ; "VG"
    jne .ident
    mov al, [VTAIL+3]              ; "1" albo "2" (z kolorami pasów jezdni)
    cmp byte [VTAIL+2], 41h        ; "A"
    jne .ident
    cmp al, 31h
    je .v1
    cmp al, 32h
    jne .ident
    mov ax, [VTAIL+4+16+96]        ; jezdnia A, B
    mov [cs:band_road], ax
    mov ax, [VTAIL+4+16+96+2]      ; pobocze A, B
    mov [cs:band_sh], ax
    mov byte [cs:band_on], 1
.v1:
    mov si, VTAIL+4
    mov cx, 8
    rep movsw
    mov dx, 3C8h
    mov al, VPAL_BASE
    out dx, al
    inc dx
    mov cx, 96
.dac:
    lodsb
    out dx, al
    loop .dac
    mov word [cs:pal_ids+(VPAL_BASE/32)*2], 0FFFFh   ; zakres zajęty paletą etapu
    mov byte [cs:vmap_on], 1
    jmp .out
.ident:
    xor al, al
    mov cx, 16
.id:
    stosb
    inc al
    loop .id
.out:
    pop es
    pop di
    pop si
    pop bx
    ret

; AL = kolor fill; w wyścigu (vmap_on) dla bufora widoku i lusterka AL = vtab[AL & 15]
vmap:
    cmp byte [cs:vmap_on], 0
    je .r
    push bx
    push dx
    mov dx, [cs:CUR_SEG]
    mov bx, [VIEW_DESC]
    cmp dx, [cs:bx+2]
    je .map
    mov bx, [MIRR_DESC]
    cmp dx, [cs:bx+2]
    jne .no
.map:
    mov bx, ax
    and bx, 0Fh
    mov al, [cs:vtab+bx]
.no:
    pop dx
    pop bx
.r:
    ret

; timer_set_rate (6059) – koniec wyścigu (powrót zegara 100 Hz do menu): mapa widoku wyłączona
h_timer_rate:
    mov byte [cs:vmap_on], 0
    mov byte [cs:band_on], 0
    push bp
    mov bp, sp
    jmp near 605Ch

vmap_on:  db 0
vtab:     db 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15

section s_buf2 start=0C175h vstart=0C175h

; gfx_dissolve4 / gfx_dissolve8(off, seg, faza): sprite 8bpp na ekran (cel bieżący) w kolumnie
; bajtowej hdr.x (piksel x = 8*hdr.x), wierszu hdr.y; 12 przebiegów wierszy, maska co wiersz
h_dissolve4:
    mov bx, dis4_masks
    mov cx, 3
    jmp dissolve
h_dissolve8:
    mov bx, dis8_masks
    mov cx, 7
dissolve:
    call dyn_flush
    push bp
    mov bp, sp
    push si
    push di
    push ds
    mov [cs:ds_masks], bx
    mov [cs:ds_and], cx
    mov al, [bp+10]
    mov [cs:ds_phase], al
    lds si, [bp+6]
    cmp word [si+0Eh], CHUNKY_PM
    je .ok
    jmp .ret
.ok:
    mov es, [cs:CUR_SEG]
    mov ax, [si]
    mov [cs:ds_w], ax           ; bajty (8 px)
    mov ax, [si+2]
    mov [cs:ds_h], ax
    mov ax, [si+8]
    shl ax, 3
    mov [cs:ds_x], ax
    mov ax, [si+0Ah]
    mov [cs:ds_y], ax
    mov [cs:ds_spr], si
    mov word [cs:ds_pass], 11
.pass:
    mov bx, [cs:ds_pass]
    mov al, [cs:bx+dis_rows]
    xor ah, ah
    mov [cs:ds_r], ax
.row:
    mov ax, [cs:ds_r]
    cmp ax, [cs:ds_h]
    jb .rowok
    jmp .nextpass
.rowok:
    ; cel
    mov bx, [cs:ds_y]
    add bx, ax
    shl bx, 1
    add bx, [cs:CUR_ROWTAB]
    mov di, [cs:bx]
    add di, [cs:ds_x]
    ; źródło (mul niszczy DX)
    mov cx, [cs:ds_w]
    shl cx, 3
    mul cx
    add ax, [cs:ds_spr]
    add ax, 10h
    mov si, ax
    ; maska wiersza
    mov bl, [cs:ds_phase]
    xor bh, bh
    and bx, [cs:ds_and]
    add bx, [cs:ds_masks]
    mov dl, [cs:bx]
    inc byte [cs:ds_phase]
    mov cx, [cs:ds_w]
.col:
    mov dh, dl
    mov bx, 8
.px:
    shl dh, 1
    jnc .skip
    mov al, [si]
    mov [es:di], al
.skip:
    inc si
    inc di
    dec bx
    jnz .px
    ror dl, 1
    loop .col
    add word [cs:ds_r], 12
    jmp .row
.nextpass:
    dec word [cs:ds_pass]
    jl .ret
    jmp .pass
.ret:
    pop ds
    pop di
    pop si
    pop bp
    retf

; span_fill_to (near, scene_render): wypełnia bieżący wiersz od SPAN_X do AX-1 kolorem BX & 15.
; DI = piksel SPAN_X w wierszu; po końcu wiersza (SPAN_X == szerokość widoku) skok do [ROW_SKIP].
span_fill:
    mov dx, [SPAN_X]
    cmp ax, dx
    jg .go
    ret
.go:
    mov cx, ax
    sub cx, dx
    mov [SPAN_X], ax
    mov es, [PLANE0]
    push bx
    and bx, 0Fh
    mov al, [cs:vtab+bx]
    cmp byte [cs:band_on], 0
    je .col
    push bp                     ; pasy jezdni: wywołania z draw_ground_front (SI = wiersz·2)
    mov bp, sp
    mov bp, [bp+4]              ; adres powrotu: [bp], [bx], [powrót]
    cmp bp, 0B53h               ; span_fill_to(span_r, 7) – jezdnia
    je .road
    cmp bp, 0B49h               ; pobocza: lewe i prawe
    je .sh
    cmp bp, 0B5Eh
    jne .nob
.sh:
    mov bx, si
    shr bx, 1
    mov bl, [cs:bandpar+bx]
    xor bh, bh
    mov al, [cs:band_sh+bx]
    jmp .nob
.road:
    mov bx, si
    shr bx, 1
    mov bl, [cs:bandpar+bx]
    xor bh, bh
    mov al, [cs:band_road+bx]
.nob:
    pop bp
.col:
    pop bx
    cld
    rep stosb
    mov ax, [SPAN_X]
    cmp ax, [VIEW_W]
    je .skip
    ret
.skip:
    add sp, 2
    jmp word [ROW_SKIP]

; ---------------------------------------------------------------------------------------------
; Dane (CS)
; ---------------------------------------------------------------------------------------------
nibtab:                          ; półbajt -> 4 bajty 00/FF (MSB = lewy piksel)
%assign n 0
%rep 16
    db ((n >> 3) & 1) * 0FFh, ((n >> 2) & 1) * 0FFh, ((n >> 1) & 1) * 0FFh, (n & 1) * 0FFh
%assign n n+1
%endrep
lowbit:                          ; maska planów -> najniższy bit
    db 0, 1, 2, 1, 4, 1, 2, 1, 8, 1, 2, 1, 4, 1, 2, 1
dis_rows:   db 0Bh, 05h, 08h, 02h, 0Ah, 04h, 07h, 01h, 09h, 03h, 06h, 00h
dis4_masks: db 11h, 88h, 44h, 22h
dis8_masks: db 01h, 08h, 40h, 02h, 10h, 80h, 04h, 20h
fillcol:    db 0
            align 2
ttab:       times 16 db 0
gp_src:     dw 0
gp_spr:     dw 0
gp_rows:    dw 0
gp_k:       dw 0
sc_step:    dw 0
sc_bsz:     dw 0
sc_src:     dw 0
sc_spr:     dw 0
sc_k:       dw 0
sc_w:       db 0, 0
ds_masks:   dw 0
ds_and:     dw 0
ds_phase:   db 0, 0
ds_w:       dw 0
ds_h:       dw 0
ds_x:       dw 0
ds_y:       dw 0
ds_spr:     dw 0
ds_pass:    dw 0
ds_r:       dw 0
rowbuf:     times 400 db 0      ; sprite row: up to 400 px (EC_4 sea `mtn2` 392 px, like the PC)


; ---------------------------------------------------------------------------------------------
; present_main_view (0094) – przed kopią widoku na ekran: nakładka deski z Amigi (zasób `hdov`
; archiwum <AUTO>DASH, carscreens.hood_overlay). Widok PC kończy się w wierszu 110, deska Amigi
; zaczyna się w 117, a maska leży na widoku (105–116):
;  1. wiersze 111–116, których nie zakrywa ani deska, ani maska: droga w perspektywie (rekordy len,
;     src, dst: src = wiersz 91 bufora + x0, dst = A000:y*320 + x0). Wiersz 110 + k to wiersz 91
;     rozciągnięty w poziomie tak, by lewa i prawa krawędź jezdni trafiły tam, gdzie postawiłby je
;     renderer z widokiem do wiersza 97 bufora (hp_setup: proste interp_span z wierszy row_l/row_r,
;     bez obcięcia do ekranu). Krawężnik idzie dalej po skosie, zamiast spływać pionowo. Przy
;     spadaniu z drogi albo bez pary wierszy – kopia wiersza 91 jak dawniej;
;  2. górna część maski (105–110) w bufor widoku (rekordy len, dst + bajty) – nie po zderzeniu
;     (DS:5490 = 2, crash_sequence: w buforze rozbita maska `hdcr`). Przy spadaniu z drogi widok
;     przewija się pod maską (bufor jest co klatkę rysowany od nowa, więc maska się nie rozmazuje).
; Bez zasobu (np. deska z .PES) – nic. Potem oryginał: select_screen, copy_own(main).
; ---------------------------------------------------------------------------------------------
%define DASH_ARC   8A92h
%define MAIN_DESC  09B2h
%define DRIVE_RES  5490h
%define ROW91      (10h + 91*320)      ; ostatni wiersz bufora widoku (seg:0010 + y*320)
hood_present:
    push bp
    push ds
    push es
    push si
    push di
    cld
    call hp_setup
    xor dl, dl
    cmp byte [DRIVE_RES], 2         ; zderzenie: w buforze rozbita maska `hdcr`
    jne .ok
    inc dl                          ; DL ≠ 0: bez maski
.ok:
    les bx, [MAIN_DESC]
    mov bp, [es:bx+2]               ; segment bufora widoku
    les bx, [DASH_ARC]
    mov ax, es
    or ax, bx
    jz .nores
    mov cx, [es:bx+4]               ; liczba zasobów
    jcxz .nores
    lea di, [bx+6]
.find:
    cmp word [es:di], 'hd'
    jne .next
    cmp word [es:di+2], 'ov'
    je .found
.next:
    add di, 4
    loop .find
.nores:
    jmp .out
.found:
    mov cx, [es:bx+4]
    shl cx, 2
    add di, cx                      ; offset zasobu (u32) w tabeli za nazwami
    shl cx, 1
    add cx, 6 + 20h                 ; dane od 6 + 8*liczba, rekordy za nagłówkiem sprite'a
    add cx, bx
    mov ax, [es:di]
    mov si, [es:di+2]
    add ax, cx
    adc si, 0                       ; SI:AX = adres względem ES:0
    mov cx, ax
    and cx, 0Fh
    shr si, 1
    rcr ax, 1
    shr si, 1
    rcr ax, 1
    shr si, 1
    rcr ax, 1
    shr si, 1
    rcr ax, 1
    mov si, es
    add ax, si
    mov ds, ax
    mov si, cx                      ; DS:SI = rekordy
    mov ax, 0A000h
    mov es, ax
.road:
    lodsw
    mov cx, ax
    jcxz .hood
    lodsw
    sub ax, ROW91                   ; x0
    mov bx, ax
    lodsw
    mov di, ax
    push dx
    push ds
    push si
    sub ax, bx                      ; (110 + k) * 320
    xor dx, dx
    mov si, 320
    div si
    sub ax, 110
    imul si, ax, 6
    add si, hp_tab                  ; wpis k: Ly, frac, int
    mov ds, bp
    mov ax, bx
    sub ax, [cs:si]                 ; m = x0 − Ly
    push ax
    jns .m1
    neg ax
.m1:
    mul word [cs:si+2]              ; DX:AX = |m| · frac (16.16)
    pop bx
    or bx, bx
    jns .m2
    neg dx
    neg ax
    sbb dx, 0
.m2:
    cmp word [cs:si+4], 0
    je .px
    add dx, bx                      ; int = 1 (kopia): + m
.px:
    mov bx, dx
    add bx, [cs:hp_l91]             ; x źródła = L91 + część całkowita
    jns .c1
    xor bx, bx
.c1:
    cmp bx, 319
    jbe .c2
    mov bx, 319
.c2:
    mov bl, [bx+ROW91]
    mov [es:di], bl
    inc di
    add ax, [cs:si+2]
    adc dx, [cs:si+4]
    loop .px
    pop si
    pop ds
    pop dx
    jmp .road
.hood:
    or dl, dl
    jnz .out
    mov es, bp
.h1:
    lodsw
    mov cx, ax
    jcxz .out
    lodsw
    mov di, ax
    rep movsb
    jmp .h1
.out:
    pop di
    pop si
    pop es
    pop ds
    pop bp
    push cs
    call 5C98h                      ; select_screen (far)
    jmp 0099h

; =============================================================================================
; Droga pod widokiem (hood_present) – martwy kod starej biblioteki między and_clip_own a and_hot
; =============================================================================================
section s_hood start=07DBFh vstart=07DBFh
; ---------------------------------------------------------------------------------------------
; Droga pod widokiem (hood_present, wiersze ekranu 111–116 = wiersze bufora 92–97): krawędzie, jakie
; narysowałby renderer z row_clip[0] = 98 – te same proste interp_span (06c3) z pary wierszy, która
; dałaby dany wiersz bufora. DS = DGROUP.
; ---------------------------------------------------------------------------------------------
%define ROW_L     0E8Ch
%define ROW_R     0F7Ch
%define ROW_SY    106Ch
%define FALL_MODE 33D4h

; hp_pair: para wierszy, z której renderer (z row_clip[0] = 98) liczyłby wiersz bufora DX: i = pierwszy
; wiersz ≥ 1 z sy ≤ DX, bp = początek serii równych sy przed i (jak w build_spans_front); CF = 1 – brak
; pary albo spadanie z drogi (wtedy zwykła kopia wiersza 91). Zachowuje DX, SI, DI.
hp_pair:
    push dx
    push si
    push di
    cmp byte [FALL_MODE], 0
    jne .no
    xor si, si
.f:
    add si, 2
    cmp si, 78h
    jae .no
    cmp [si+ROW_SY], dx
    jg .f
    lea di, [si-2]
.b:
    or di, di
    jz .ok
    mov ax, [di+ROW_SY]
    cmp ax, [di+ROW_SY-2]
    jne .ok
    sub di, 2
    jmp .b
.ok:
    mov ax, [si+ROW_SY]
    mov [cs:hp_sy], ax
    mov dx, [di+ROW_SY]
    sub dx, ax
    jle .no
    mov [cs:hp_dy], dx
    mov [cs:hp_a], si
    mov [cs:hp_b], di
    clc
    jmp .r
.no:
    stc
.r:
    pop di
    pop si
    pop dx
    ret

; ip_val: AX = wartość tablicy wierszy [BX] w wierszu bufora DX na prostej hp_a -> hp_b, dokładnie
; jak krok interp_span: a + znak(d)·⌊t·|d|/dy⌋, a dla |d| > dy ⌈…⌉ (t = DX − sy(hp_a)).
; CF = 1 – przepełnienie dzielenia. Niszczy DX.
ip_val:
    push si
    push di
    push cx
    mov si, [cs:hp_a]
    mov di, [cs:hp_b]
    mov cx, [bx+di]
    mov si, [bx+si]
    sub cx, si
    mov di, cx
    jns .p
    neg cx
.p:
    mov ax, dx
    sub ax, [cs:hp_sy]
    mul cx
    cmp cx, [cs:hp_dy]
    jbe .fl
    add ax, [cs:hp_dy]
    adc dx, 0
    sub ax, 1
    sbb dx, 0
.fl:
    cmp dx, [cs:hp_dy]
    jae .ovf
    div word [cs:hp_dy]
    or di, di
    jns .q
    neg ax
.q:
    add ax, si
    clc
    jmp .r
.ovf:
    stc
.r:
    pop cx
    pop di
    pop si
    ret

hp_a:   dw 0
hp_b:   dw 0
hp_sy:  dw 0
hp_dy:  dw 0

; hp_setup (DS = DGROUP): hp_l91 i hp_tab[k] (k = 1..6: Ly, frac, int) – wiersz 91 + k bufora to
; wiersz 91 w skali frac = w91 / wy (16.16) od lewej krawędzi: x źródła = L91 + (x − Ly) · frac.
; Wpis „kopia” (int = 1, frac = 0, Ly = L91) – x źródła = x.
hp_setup:
    xor ax, ax
    mov [cs:hp_l91], ax
    mov dx, 91
    call hp_pair
    jc .copy
    mov bx, ROW_L
    call ip_val
    jc .copy
    mov [cs:hp_l91], ax
    mov bx, ROW_R
    mov dx, 91
    call ip_val
    jc .copy0
    sub ax, [cs:hp_l91]
    mov [cs:hp_w91], ax             ; w91 > 0 sprawdza porównanie niżej (wy > w91 > 0)
    jle .copy0
    mov cx, 6
    mov di, hp_tab + 6
.k:
    mov dx, 98
    sub dx, cx                      ; 91 + k, k = 7 − CX
    call hp_pair                    ; para wierszy dla 91 + k (dolina: wiersz 1 wchodzi w widok)
    jc .kc
    push dx
    mov bx, ROW_L
    call ip_val
    pop dx
    jc .kc
    mov [cs:di], ax                 ; Ly
    mov bx, ROW_R
    call ip_val
    jc .kc
    sub ax, [cs:di]                 ; wy
    cmp ax, [cs:hp_w91]
    jle .kc
    mov bx, ax
    mov dx, [cs:hp_w91]
    xor ax, ax
    div bx
    cmp dx, 1                       ; w górę: prawa krawędź (x = Ry) trafia dokładnie w R91
    cmc
    adc ax, 0
    mov [cs:di+2], ax
    mov word [cs:di+4], 0
    jmp .kn
.kc:
    mov ax, [cs:hp_l91]
    mov [cs:di], ax
    mov word [cs:di+2], 0
    mov word [cs:di+4], 1
.kn:
    add di, 6
    loop .k
    ret
.copy0:
    mov word [cs:hp_l91], 0
.copy:
    mov cx, 6
    mov di, hp_tab + 6
.c:
    mov word [cs:di], 0
    mov word [cs:di+2], 0
    mov word [cs:di+4], 1
    add di, 6
    loop .c
    ret

hp_l91: dw 0
hp_w91: dw 0
hp_tab: times 7*3 dw 0              ; wpisy k = 0..6 (0 nieużywany)

; ---------------------------------------------------------------------------------------------
; Rozrusznik w salonie (showroom_drive 0143, z s_snd dla miejsca). Po czekaniu 150 tyknięć auto stoi,
; gra `sstr`; przez START_LEAD tyknięć kręci rozrusznik (auto stoi), potem klatki szyby rozłożone
; równo do końca próbki (snd_frame zamiast deadline(83CA) w pętli klatek, 0143:03F8) i odjazd, gdy
; próbka cichnie (snd_eng czeka jeszcze na snd_busy). Bez SB – czasy z gry bez zmian.
; ---------------------------------------------------------------------------------------------
%define START_LEAD 170                  ; tyknięcia: kręcenie rozrusznikiem do zapłonu (sfx/starter ~2 s)
%define SHOW_FRAME 83CCh                ; DS: bieżąca klatka szyby; [bp-272h] showroom_drive: ich liczba

snd_start:                              ; showroom_drive 03CB: czekanie(150), potem rozrusznik
    push bp
    mov bp, sp
    push word [bp+8]
    push word [bp+6]
    push cs
    call near 6A6Ah                     ; czekanie (far), AX = klawisz
    add sp, 4
    pop bp                              ; BP = ramka showroom_drive: archiwum <AUTO>ST w [bp-6Ch]
    or ax, ax                           ; AX, BX, CX, DX, ES – rejestry robocze wywołania far (MSC)
    jnz .r
    mov [cs:snd_end], ax
    mov [cs:snd_end+2], ax
    mov ax, 'ss'
    mov dx, 'tr'
    les bx, [bp-6Ch]
    call snd_find_play
    cmp byte [cs:snd_busy], 0
    je .z
    mov ax, [cs:snd_tot]
    mov cx, 100
    mul cx
    div word [cs:snd_rate]              ; AX = długość próbki w tyknięciach (100 Hz)
    push ax
    push cs
    call near 79C8h                     ; DX:AX = licznik tyknięć
    pop cx
    add ax, cx
    adc dx, 0
    mov [cs:snd_end], ax
    mov [cs:snd_end+2], dx
    xor ax, ax
    push ax
    mov ax, START_LEAD
    push ax
    push cs
    call near 7A10h                     ; termin = teraz + START_LEAD
    add sp, 4
    push cs
    call near 6A4Ah                     ; czekanie do terminu, AX = klawisz (przerywa jak w grze)
    retf
.z: xor ax, ax
.r: retf

snd_frame:                              ; 03F8: deadline(83CA) przed każdą klatką szyby
    push bp
    mov bp, sp
    cmp byte [cs:snd_busy], 0
    je .orig
    mov ax, [cs:snd_end]
    or ax, [cs:snd_end+2]
    jz .orig
    push cs
    call near 79C8h
    mov cx, [cs:snd_end]
    mov bx, [cs:snd_end+2]
    sub cx, ax
    sbb bx, dx                          ; BX:CX = do końca próbki
    jnz .orig                           ; po końcu (albo daleko) – czas z gry
    mov bx, [bp]                        ; BP showroom_drive
    mov ax, [ss:bx-272h]
    sub ax, [SHOW_FRAME]                ; klatki do końca (z bieżącą)
    jle .orig
    xchg ax, cx
    xor dx, dx
    div cx                              ; AX = tyknięcia na klatkę
    cmp ax, [bp+6]
    jbe .orig                           ; nie szybciej niż w grze
    mov [bp+6], ax                      ; argument wywołującego (cdecl – zdejmuje go sam)
    mov word [bp+8], 0
.orig:
    pop bp
    jmp near 7A10h                      ; deadline(ticks)

snd_end:  dw 0, 0                       ; licznik tyknięć końca rozrusznika (0 = bez dźwięku)

; (dalej podpięcie IRQ Sound Blastera - w s_line brak miejsca)
; AL = IRQ: wektor, port i bit maski, numer w napisie; potem wektor snd_irq i odmaskowanie (IF = 0 w środku)
sb_hook:
    push ax
    aam
    add ax, 3030h
    cmp ah, '0'
    jne .t
    mov ah, ' '
.t:
    xchg al, ah
    mov [cs:ban_irq], ax
    pop ax
    mov cl, al
    and cl, 7
    mov ah, 1
    shl ah, cl
    mov [cs:sb_bit], ah
    mov dx, 21h
    add al, 8
    cmp al, 10h
    jb .m
    add al, 60h                 ; IRQ 8-15: wektory 70h-77h
    mov dl, 0A1h
.m:
    mov [cs:sb_pic], dx
    xor ah, ah
    shl ax, 2
    mov [cs:sb_vec], ax
    cli
    push es
    push bx
    xor bx, bx
    mov es, bx
    mov bx, ax
    mov ax, [es:bx]
    mov [cs:snd_old], ax
    mov ax, [es:bx+2]
    mov [cs:snd_old+2], ax
    pop bx
    pop es
    mov ax, snd_irq
    call set_vec
    in al, dx
    mov [cs:snd_pic], al
    mov ah, [cs:sb_bit]
    not ah
    and al, ah
    out dx, al
    sti
    ret

; ---------------------------------------------------------------------------------------------
; Dźwięk w wyścigu (td2edit/vga/sound.py): silnik z Amigi i jeden efekt naraz, miksowane programowo
; do bloków 128 B przy stałych 10 kHz (stała czasu SB bez zmian – wysokość silnika to krok odczytu).
; Głos = segment próbki, pozycja 16.8 (słowo + bajt ułamka), krok 8.8, koniec, długość pętli.
; Próbki są wstępnie ściszone (silnik do ±63, efekty do ±64), więc suma mieści się w bajcie bez
; obcinania: wyjście = e + f + 80h (bez znaku, mod 256). Wyłączony głos czyta bajt ciszy w CS krokiem 0.
; Bufory MIX_BUF0/1 (CS, martwa reszta starego `dissolve4` za wejściem 8CD8) – jeden gra (DMA),
; drugi czeka zmiksowany; przerwanie
; SB (w trybie wyścigu wektor 0Fh -> mix_isr) od razu puszcza gotowy i miksuje następny. Blok przez
; granicę 64 KB dzieli snd_block (jak dotąd).
; Wyzwalacze (build.FAR_CALLS, wszystkie w 06c9):
;   3fe3 timer_add_routine(sfx_tick)  -> snd_hadd   SB i `seng` w <AUTO>DASH: procedura zegara snd_rtick
;                                                    zamiast sfx_tick (bez SB: sfx_tick jak dawniej)
;   1b4e sfx_set_loop(DS:1352)        -> snd_hloop  silnik od nowa (każde życie), start miksowania
;   1b9b sfx_clear_loop()             -> snd_hcut   koniec jazdy: cisza silnika i pętli, zderzenie gra dalej
;   1bd7 sfx_clear_loop()             -> snd_hend   koniec etapu: stop, wektor IRQ 7 z powrotem na snd_irq
;   3537 sfx_play(549F) crash_sequence -> snd_hcrash `sfcr` (sfx/shortcrash)
;   3648 sfx_play(549F) engine_smoke  -> snd_hsmoke `sfcr`
;   4a39 sfx_play(5494) hit_object    -> snd_hbump  `sfbu` (sfx/bump)
;   1c6d and_own(GOVR) – koniec gry    -> snd_hgovr  `sfgo` (sfx/gameover), potem rysunek jak dawniej
; Co tyknięcie (snd_rtick): krok silnika z obrotów DS:332A jak na Amidze (okres 2398600/obroty,
; zegar Pauli 3546895 Hz), efekt wg priorytetu gry PC: syrena (DS:3374, wysokość z DS:5FDA) > radar
; (DS:33BC, od zbocza) > pisk opon (DS:336F); zderzenie, uderzenie i koniec gry grają do końca.
; Ctrl-S (DS:5EFB bit 0) i pauza (DS:5EFE) – blok ciszy.
; ---------------------------------------------------------------------------------------------
%define MIX_RATE  10000
%define MIX_N     128
%define MIX_BUF0  08CE0h
%define MIX_BUF1  (MIX_BUF0 + MIX_N)
%define ROAD_ARC  8A8Eh
%define DASH_ARC  8A92h
%define RPM_DISP  332Ah
%define SKID      336Fh
%define SIREN_ON  3374h
%define RADAR     33BCh
%define TONE_FX   5FDAh
%define SND_EN    5EFBh
%define PAUSED    5EFEh
%define FX_CRASH  1
%define FX_BUMP   2
%define FX_GOVR   3                     ; 1..FX_GOVR: grają do końca
%define FX_RADAR  4
%define FX_SIREN  5
%define FX_SQUEAL 6

ENTRY 08A0Fh, snd_hadd
ENTRY 08A12h, snd_hloop
ENTRY 08A15h, snd_hcut
ENTRY 08A18h, snd_hend
ENTRY 08A1Bh, snd_hcrash
ENTRY 08A1Eh, snd_hsmoke
ENTRY 08A21h, snd_hbump
ENTRY 08A24h, snd_hgovr

section s_race start=08A27h vstart=08A27h
snd_hadd:                               ; sim_stage_start: timer_add_routine(sfx_tick), DS = DGROUP
    pusha
    push es
    mov byte [cs:mix_ok], 0
    mov [cs:snd_ds], ds
    call snd_init
    cmp byte [cs:snd_st], 1
    jne .pc
    mov ax, 'se'
    mov dx, 'ng'
    les bx, [DASH_ARC]
    call race_find
    jc .pc
    mov [cs:er_seg], es
    mov ax, [es:si]
    mov [cs:er_len], ax
    add si, 6
    mov [cs:er_beg], si
    add ax, si
    mov [cs:er_end], ax
    mov byte [cs:mix_ok], 1
    pop es
    popa
    push bp
    mov bp, sp
    mov word [bp+6], snd_rtick          ; argument: procedura zegara
    pop bp
    jmp near 614Ch
.pc:
    pop es
    popa
    jmp near 614Ch

snd_hloop:                              ; nowe życie: silnik od początku pętli (AX roboczy jak w 7946)
    cmp byte [cs:mix_ok], 0
    jne .sb
    jmp near 7946h
.sb:
    pusha
    push ds
    push es
    pushf
    cli
    mov ax, [cs:er_seg]
    mov [cs:eng_seg], ax
    mov ax, [cs:er_beg]
    mov [cs:eng_pos], ax
    mov ax, [cs:er_end]
    mov [cs:eng_end], ax
    mov ax, [cs:er_len]
    mov [cs:eng_len], ax
    mov word [cs:eng_int], 0
    mov byte [cs:eng_fs], 50            ; ok. 2 kHz (wolne obroty) do pierwszego tyknięcia
    mov byte [cs:eng_on], 1
    cmp byte [cs:mix_on], 0
    jne .x
    xor al, al
    call fx_start
    call mix_go
.x:
    popf
    pop es
    pop ds
    popa
    retf

snd_hcut:                               ; koniec jazdy (wynik != 0): cisza silnika i pętli
    cmp byte [cs:mix_ok], 0
    je .x
    pusha
    pushf
    cli
    call eng_off
    cmp byte [cs:fx_cur], FX_GOVR
    jbe .k
    xor al, al
    call fx_start
.k:
    popf
    popa
.x:
    jmp near 7971h

snd_hend:                               ; koniec etapu: stop i zwykłe przerwanie SB
    cmp byte [cs:mix_on], 0
    je .x
    call mix_drain
    pusha
    pushf
    cli
    call eng_off
    xor al, al
    call fx_start
    mov byte [cs:mix_on], 0
    mov word [cs:snd_rem], 0
    mov word [cs:snd_len], 0
    mov byte [cs:snd_busy], 0
    mov ah, 0D0h
    call dsp_w
    mov ax, snd_irq
    call set_vec
    popf
    popa
.x:
    jmp near 7971h

snd_hcrash:
snd_hsmoke:
    mov al, FX_CRASH
    call fx_hook
    jc .pc
    retf
.pc:
    jmp near 7977h

snd_hbump:
    mov al, FX_BUMP
    call fx_hook
    jc .pc
    retf
.pc:
    jmp near 7977h

snd_hgovr:
    mov al, FX_GOVR
    call fx_hook
    jmp near 80CAh                      ; and_own(GOVR)

; AL = efekt; CF = 1: wyścig bez SB (wywołujący idzie dalej jak dawniej). Zachowuje rejestry.
fx_hook:
    cmp byte [cs:mix_on], 0
    jne .go
    stc
    ret
.go:
    pusha
    push ds
    push es
    mov ds, [cs:snd_ds]
    call fx_start
    pop es
    pop ds
    popa
    clc
    ret

; procedura zegara (100 Hz, IF = 0, DS = DGROUP) w miejscu sfx_tick
snd_rtick:
    cmp byte [cs:mix_ok], 0
    jne .sb
    jmp near 6269h                      ; bez SB / bez próbek: głośniczek jak dawniej
.sb:
    pusha
    push es
    cmp byte [cs:eng_on], 0
    je .x
    mov ax, [RPM_DISP]
    cmp ax, 1333                        ; okres Amigi najwyżej 1800 (2398600/1800)
    jae .r1
    mov ax, 1333
.r1:
    mov dx, 2481                        ; krok 8.8 = obroty · 1,4787 Hz · 256 / 10 kHz
    mul dx
    cmp dx, 511                         ; całkowita część kroku 0..1
    jbe .r2
    mov dx, 511
.r2:
    mov [cs:eng_fs], dl
    mov dl, dh
    xor dh, dh
    mov [cs:eng_int], dx
    mov al, [cs:fx_cur]
    dec al
    cmp al, FX_GOVR
    jb .x                               ; zderzenie, uderzenie, koniec gry – do końca
    mov ah, [RADAR]
    xchg ah, [cs:fx_rad]                ; AH = poprzedni stan radaru
    xor bl, bl
    cmp byte [SIREN_ON], 0
    je .ns
    mov bl, FX_SIREN
    jmp short .ap
.ns:
    cmp byte [cs:fx_rad], 0
    je .nr
    or ah, ah
    jnz .si                             ; radar trwa: bez zmian
    mov al, FX_RADAR
    jmp short .go                       ; zbocze: od nowa
.nr:
    cmp byte [SKID], 0
    je .ap
    mov bl, FX_SQUEAL
.ap:
    mov al, bl
    cmp al, [cs:fx_cur]
    je .si
.go:
    call fx_start
.si:
    cmp byte [cs:fx_cur], FX_SIREN
    jne .x
    mov bx, [TONE_FX]
    cmp bx, 959
    jb .x
    mov dx, 3
    mov ax, 0BA8Dh                      ; 1193182 · 8 · 256 / 10000: 8 próbek na okres tonu PC
    div bx
    mov [cs:fx_fs], al
.x:
    pop es
    popa
    retf

eng_off:
    mov byte [cs:eng_on], 0
    mov [cs:eng_seg], cs
    mov word [cs:eng_pos], snd_sil
    mov word [cs:eng_end], snd_sil + 1
    mov word [cs:eng_len], 1
    mov word [cs:eng_int], 0
    mov byte [cs:eng_fs], 0
    ret

; AL = efekt (0 = cisza), DS = DGROUP; niszczy AX, BX, CX, DX, SI, DI, ES
fx_start:
    pushf
    cli
    mov ah, al
    mov byte [cs:fx_cur], 0
    mov [cs:fx_seg], cs
    mov word [cs:fx_pos], snd_sil
    mov word [cs:fx_end], snd_sil + 1
    mov byte [cs:fx_fs], 0
    mov bl, al
    xor bh, bh
    shl bx, 2
    jz .x
    push ax
    mov ax, [cs:bx + fx_names - 4]
    mov dx, [cs:bx + fx_names - 2]
    les bx, [ROAD_ARC]
    call race_find
    pop cx                              ; CH = efekt
    jc .x
    mov [cs:fx_seg], es
    mov ax, [es:si]
    mov [cs:fx_len], ax
    add si, 6
    mov [cs:fx_pos], si
    add ax, si
    mov [cs:fx_end], ax
    mov al, [es:si-2]
    mov [cs:fx_loop], al
    mov ax, [es:si-4]                   ; Hz -> krok 8.8 (Hz · 256 / 10000, < 1)
    mov dl, ah
    xor dh, dh
    mov ah, al
    xor al, al
    mov bx, MIX_RATE
    div bx
    or ah, ah
    jz .s
    mov al, 0FFh
.s:
    mov [cs:fx_fs], al
    mov byte [cs:fx_frac], 0
    mov [cs:fx_cur], ch
.x:
    popf
    ret

section s_race2 start=0C987h vstart=0C987h      ; martwy draw_line_or
; ES:BX = archiwum (0:0 = brak), AX:DX = nazwa -> CF = 0: ES:SI = nagłówek (długość, Hz, pętla), SI < 16
race_find:
    mov cx, es
    or cx, bx
    jz .no
    mov cx, [es:bx+4]
    jcxz .no
    lea di, [bx+6]
.f:
    cmp [es:di], ax
    jne .n
    cmp [es:di+2], dx
    je .ok
.n:
    add di, 4
    loop .f
.no:
    stc
    ret
.ok:
    mov cx, [es:bx+4]
    shl cx, 2
    add di, cx                          ; offset zasobu (u32) za nazwami
    shl cx, 1
    add cx, 6 + 20h
    add cx, bx
    mov ax, [es:di]
    mov dx, [es:di+2]
    add ax, cx
    adc dx, 0
    mov si, ax                          ; ES + DX:AX/16 : SI&15
    and si, 0Fh
    shr dx, 1
    rcr ax, 1
    shr dx, 1
    rcr ax, 1
    shr dx, 1
    rcr ax, 1
    shr dx, 1
    rcr ax, 1
    mov cx, es
    add cx, ax
    mov es, cx
    clc
    ret

; Koniec etapu: zderzenie, uderzenie albo koniec gry (GOVR gra tuż przed 1bd7) dogrywa do końca.
; Czeka przez hlt (budzą je zegar 100 Hz i SB ~78 Hz), najwyżej MIX_DRAIN przerwań (~1,3 s);
; przy wyciszeniu (Ctrl-S, pauza) nie czeka wcale – próbka wtedy nie postępuje.
MIX_DRAIN equ 240
mix_drain:
    push ax
    push cx
    push es
    mov es, [cs:snd_ds]
    mov cx, MIX_DRAIN
    sti
.w: mov al, [cs:fx_cur]
    dec al
    cmp al, FX_GOVR
    jae .x                              ; nic jednorazowego (0 albo pętla)
    test byte [es:PAUSED], 1
    jnz .x
    test byte [es:SND_EN], 1
    jz .x
    hlt
    loop .w
.x: pop es
    pop cx
    pop ax
    ret

; AX = procedura przerwania IRQ karty (offset w CS)
set_vec:
    push es
    push bx
    xor bx, bx
    mov es, bx
    mov bx, [cs:sb_vec]
    mov [es:bx], ax
    mov [es:bx+2], cs
    pop bx
    pop es
    ret


; start miksowania (IF = 0): wektor, oba bufory, pierwszy blok
mix_go:
    mov ah, 0D0h
    call dsp_w
    mov ax, mix_isr
    call set_vec
    mov byte [cs:mix_on], 1
    mov byte [cs:snd_busy], 1
    mov byte [cs:eng_frac], 0
    mov di, MIX_BUF0
    call mix_fill
    mov bx, MIX_BUF0
    call mix_play
    mov di, MIX_BUF1
    mov [cs:mix_cur], di
    jmp mix_fill

; BX = bufor w CS -> blok DMA (snd_block, 10 kHz)
mix_play:
    mov cx, MIX_N
play_cs:                                ; BX = bufor w CS, CX = długość
    mov ax, cs
    mov dx, ax
    shl ax, 4
    shr dx, 12
    add ax, bx
    adc dx, 0
    mov [cs:snd_lin], ax
    mov [cs:snd_lin+2], dx
    mov [cs:snd_rem], cx
    mov word [cs:snd_len], 0
    mov word [cs:snd_rate], MIX_RATE
    jmp snd_block

mix_isr:
    pusha
    push ds
    push es
    mov dx, SB_BASE + 0Eh
    in al, dx                           ; potwierdzenie DSP
    cmp word [cs:snd_rem], 0
    jne .rest
    mov bx, [cs:mix_cur]
    push bx
    call mix_play                       ; od razu gotowy bufor
    pop di
    xor di, MIX_BUF0 ^ MIX_BUF1
    mov [cs:mix_cur], di
    call mix_fill                       ; i następny
    jmp short .eoi
.rest:
    call snd_block                      ; reszta bloku za granicą 64 KB
.eoi:
    call sb_eoi
    pop es
    pop ds
    popa
    iret

; DI = bufor w CS: MIX_N próbek; niszczy wszystko poza SP
mix_fill:
    cld
    mov es, [cs:snd_ds]
    test byte [es:PAUSED], 1
    jnz .mute
    test byte [es:SND_EN], 1
    jz .mute
    mov ds, [cs:eng_seg]
    mov si, [cs:eng_pos]
    mov bl, [cs:eng_frac]
    mov dl, [cs:eng_fs]
    mov cx, [cs:eng_int]
    mov es, [cs:fx_seg]
    mov bp, [cs:fx_pos]
    mov bh, [cs:fx_frac]
    mov dh, [cs:fx_fs]
    lea ax, [di + MIX_N]
    mov [cs:mix_end], ax
.l:
    mov al, [si]
    mov ah, [es:bp]
    add bl, dl
    adc si, cx
    add bh, dh
    adc bp, 0
    add al, ah
    xor al, 80h
    mov [cs:di], al
    inc di
    cmp si, [cs:eng_end]
    jae .ew
.e:
    cmp bp, [cs:fx_end]
    jae .fw
.f:
    cmp di, [cs:mix_end]
    jb .l
    mov [cs:eng_pos], si
    mov [cs:eng_frac], bl
    mov [cs:fx_seg], es
    mov [cs:fx_pos], bp
    mov [cs:fx_frac], bh
    mov [cs:fx_fs], dh
    ret
.ew:
    sub si, [cs:eng_len]
    jmp short .e
.fw:
    cmp byte [cs:fx_loop], 0
    je .fe
    sub bp, [cs:fx_len]
    jmp short .f
.fe:
    push cs                             ; efekt jednorazowy skończony: cisza
    pop es
    mov bp, snd_sil
    xor dh, dh
    mov word [cs:fx_end], snd_sil + 1
    mov byte [cs:fx_cur], 0
    jmp short .f
.mute:
    push cs
    pop es
    mov cx, MIX_N
    mov al, 80h
    rep stosb
    ret

fx_names: db 'sfcr', 'sfbu', 'sfgo', 'sfra', 'sfsi', 'sfsq'
snd_sil:  db 80h
mix_ok:   db 0                          ; etap z SB i próbką silnika
mix_on:   db 0                          ; miksowanie (DMA) trwa
eng_on:   db 0
eng_frac: db 0
eng_fs:   db 0
fx_cur:   db 0
fx_rad:   db 0
fx_loop:  db 0
fx_frac:  db 0
fx_fs:    db 0
eng_int:  dw 0
eng_seg:  dw 0
eng_pos:  dw 0
eng_end:  dw 0
eng_len:  dw 1
er_seg:   dw 0
er_beg:   dw 0
er_end:   dw 0
er_len:   dw 0
fx_seg:   dw 0
fx_pos:   dw 0
fx_end:   dw 0
fx_len:   dw 1
mix_cur:  dw 0
mix_end:  dw 0

; Odroczone palety „w locie” (mp_dyn, dyn_flush): kopia RGB dla każdego z 4 slotów (po 96 B). Poza
; obszarem s_misc/s_blit, bo tam brak miejsca; martwy draw_line_or – wolne bajty.
dyn_shadow: times 4*96 db 0
