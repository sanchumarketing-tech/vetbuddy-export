-- undo 66: put back the 26 Nov cd_break (sql/47_calldesk_breaks.sql, function part), drop cd_meeting and the helper.
-- Run sql/47_calldesk_breaks.sql again after this (it is safe to re-run), then:
drop function if exists public.cd_meeting(text);
drop function if exists calldesk.pause_(text, text);
-- the kind column is harmless and can stay: alter table calldesk.agent_breaks drop column kind;
