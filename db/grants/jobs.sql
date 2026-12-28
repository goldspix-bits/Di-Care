-- What the login of the jobs needs beside the rights in application.sql.
-- Put the name of the login in the place of {role}.
GRANT EXECUTE ON FUNCTION public.weekly_managers(text) TO {role};
-- The figures for the head office.
GRANT EXECUTE ON FUNCTION public.network_due(text, integer) TO {role};
GRANT INSERT, UPDATE ON network_figure TO {role};
