-- Undo of sql/72_pawdesk.sql: removes Home / Sanchu Connect / Dump data and functions, notes included. Lab Desk is not touched.
begin;
drop function if exists public.pd_list(text, text, text, text, text, text, int, int, text[]), public.pd_contact(text),
  public.pd_note_save(text, text, date, text), public.pd_home();
drop schema if exists paw cascade;
commit;
notify pgrst, 'reload schema';
