--
-- Attack Vector Investigation SQL
--
-- Working SQL examples for investigating privilege escalation attack vectors.
--
-- Topics covered:
--   - Adopted authority program analysis (DYNUSRPRF settings)
--   - SWAP_DYNUSRPRF mitigation
--   - Trigger detection on exposed files
--   - Command authority verification
--
stop;
-- =============================================================================================
-- Adopted Authority: Check DYNUSRPRF settings
-- Programs with NAMING(*SQL) default USRPRF(*OWNER) for BOTH static AND dynamic SQL.
-- Many programs adopt authority unknowingly due to this default.
-- =============================================================================================
SELECT program_library, program_name, program_type, user_profile, dynamic_user_profile
  FROM qsys2.program_info
  WHERE user_profile = '*OWNER'
    AND program_schema NOT LIKE 'Q%'
    AND program_schema NOT LIKE 'SYS%'
  ORDER BY program_library, program_name;
stop;
-- =============================================================================================
-- Adopted Authority: Quick mitigation via SWAP_DYNUSRPRF
-- Changes dynamic user profile from *OWNER to *USER without recompilation.
-- Use for programs that don't need elevated authority for dynamic SQL.
-- =============================================================================================
-- CALL QSYS2.SWAP_DYNUSRPRF('library_name', 'program_name', '*PGM');
stop;
-- =============================================================================================
-- Trigger Detection: Find triggers on files exposed to trigger attack
-- Cross-reference with adopted authority to detect privilege escalation chains.
-- =============================================================================================
SELECT trigger_library, trigger_name, event_object_library, event_object,
       action_timing, event_manipulation, enabled
  FROM qsys2.systriggers
  WHERE event_object_library NOT LIKE 'Q%'
    AND event_object_library NOT LIKE 'SYS%'
  ORDER BY event_object_library, event_object;
stop;
-- =============================================================================================
-- Command Authority: Check audit settings on attack vector commands
-- These 7 commands are "commands that bad actors love" per IBM i security guidance.
-- =============================================================================================
SELECT system_object_name, object_type, object_audit
  FROM TABLE(qsys2.object_statistics('QSYS', '*CMD',
    'ADDPFTRG CRTPGM CRTSRVPGM SAVOBJ SAVLIB CRTDUPOBJ CPYF'))
  ORDER BY system_object_name;
stop;
