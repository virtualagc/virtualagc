### FILE="Main.annotation"
## Copyright:	Public domain.
## Filename:	DUMMY_501_INITIALIZATION.agc
## Purpose:	Part of a candidate reconstruction of the source code for
##		Solarium 054, the original release of the Command Module's
##		(CM) Apollo Guidance Computer (AGC) software for Apollo 4
##		and 6. It was created from Solarium 055, a rope module
##		dump of Corona 261, and Tindallgram 66-FM1-168. This release
##		contained a scaling bug that prevented the Average-G integrator
##		from working at altitudes above ~3000 n.mi. Solarium 55 was
##		released as a patch fix, changing only a single rope module.
##
##		NOTE: Unlike most other reconstructions, this reconstruction
##		has not been verified against bank checksums, since none are
##		available. Despite this, we believe that the changes that have
##		been applied are very plausible, and likely correct.
##
## Assembler:	yaYUL --block1
## Contact:	Jim Lawton <jim DOT lawton AT gmail DOT com>
## Website:	www.ibiblio.org/apollo/index.html
## Mod history:	2026-11-25 MAS	Created from Solarium 55.

## Page 697
		BANK	33
BEGINNER	TC	BANKCALL	# CHANGE IMUMODE AS REQUIRED.
CADRMODE	CADR	IMUREENT

BEGIN501	TC	INTPRET
		VMOVE	1
		ITC
			RN
			CALCGRAV

		EXIT	0
		TC	PHASCHNG	# SETUP SOME PHASE INFO.
EXITLOC2	OCT	00105		# 5.1 MODE GOES WITH READACCS.

		INHINT
		CS	TIME1
		AD	STARTDT1
		TC	WAITLIST
		CADR	READACCS

		CS	TIME1		# SPARE START ROUTINE
		AD	STARTDT2
		TC	WAITLIST
		CADR	START2

		TC	ENDOFJOB

## (JL) seems to be an arg missing. Is YUL assuming 0? Generates 07435.
BEGINSW		TC	BANKCALL	# WAIT FOR MODE SWITCH IF NECESSARY.
		CADR	IMUSTALL
		TC

		TC	ENDOFJOB

		DEC	0		# HOLE FOR 2DEC PATCHING STARTDT1 -1
STARTDT1	DEC	200
STARTDT2	DEC	830

START2		CAF	PRIO27
		TC	FINDVAC
		CADR	S4BSMSEP

		TC	TASKOVER
