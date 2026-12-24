-- All rights of the login that sends the reports about this installation. It can read
-- no table. Put the name of the login in the place of {role}.
GRANT USAGE ON SCHEMA public TO {role};
GRANT EXECUTE ON FUNCTION public.usage_configured(boolean),
    public.usage_prepare(text, text), public.usage_next(), public.usage_sent(bigint),
    public.usage_renew() TO {role};
