### FILE="Main.annotation"
## Copyright:   Public domain.
## Filename:    SUM_CHECK_END_OF_BANK_MARKERS.agc
## Purpose:     A section of Sundial D.
##              It is part of the reconstructed source code for the penultimate
##              release of the Block II Command Module system test software.
##              Shortly after its release, a bug was found in the gyrocompassing
##              software that caused random restarts. Sundial E was created to
##              fix this bug, and no Sundial D ropes were ever manufactured.
##              No original listings of this program are available; instead,
##              this file was created via disassembly of dumps of Sundial E core
##              rope modules and comparison with other AGC programs. The patch
##              for the gyrocompassing bug was then removed.
##
##              NOTE: Unlike most other reconstructions, this reconstruction
##              has not been verified against bank checksums, since none are
##              available. Despite this, we believe that the changes that have
##              been applied are very plausible, and likely correct.
##
## Assembler:   yaYUL
## Contact:     Ron Burkey <info@sandroid.org>.
## Website:     www.ibiblio.org/apollo/index.html
## Mod history: 2026-12-16 MAS  Created from Sundial E.


                SETLOC  ENDIMUF
                TC
                TC

                SETLOC  ENDINTF
                TC
                TC

                SETLOC  ENDINTS0
                TC
                TC

                SETLOC  ENDSLFS2
                TC
                TC

                SETLOC  ENDRTBSS
                TC
                TC

                SETLOC  ENDDNTMS
                TC
                TC

                SETLOC  ENDIMUS1
                TC
                TC

                SETLOC  ENDCSITS
                TC
                TC

                SETLOC  ENDSLFS1
                TC
                TC

                SETLOC  ENDEXTVS
                TC
                TC

                SETLOC  ENDT4S
                TC
                TC

                SETLOC  ENDSMODS
                TC
                TC

                SETLOC  ENDIMUS3
                TC
                TC

                SETLOC  ENDPRELS
                TC
                TC

                SETLOC  ENDPREL1
                TC
                TC

                SETLOC  ENDIMUS2
                TC
                TC

                BANK    20
                TC
                TC

                BANK    21
                TC
                TC
