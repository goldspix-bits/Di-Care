-- What the login of the weekly job needs beside the rights in application.sql.
-- Put the name of the login in the place of {role}.
GRANT EXECUTE ON FUNCTION public.weekly_managers(text) TO {role};
