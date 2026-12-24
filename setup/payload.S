/* the zip with the launcher's files, made by package.sh (OAC_PAYLOAD = its path) */
#ifdef _WIN32
    .section .rdata,"dr"
#else
    .section .rodata,"a",@progbits
#endif
    .globl oac_payload
    .globl oac_payload_end
    .balign 16
oac_payload:
    .incbin OAC_PAYLOAD
oac_payload_end:
    .byte 0
#ifndef _WIN32
    .section .note.GNU-stack,"",@progbits
#endif
