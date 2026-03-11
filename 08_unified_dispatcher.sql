SET search_path TO flathr, public;

-- ============================================================
-- Unified dispatcher
-- ============================================================

CREATE OR REPLACE FUNCTION flathr.load_one(id BIGINT)
RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE
    js JSONB;
    modality TEXT;
BEGIN
    SELECT json_value INTO js
    FROM public.extradicomtags
    WHERE public.extradicomtags.id = load_one.id;

    IF js IS NULL THEN
        RETURN;
    END IF;

    modality := js->>'Modality';

    IF modality = 'RTPLAN' THEN
        PERFORM flathr.load_RTPlan(js);

    ELSIF modality = 'RTSTRUCT' THEN
        PERFORM flathr.load_RTSTRUCT(js);

    ELSIF modality = 'RTDOSE' THEN
        PERFORM flathr.load_RTDOSE(js);

    ELSIF modality = 'REG' THEN
        PERFORM flathr.load_REG(js);

    ELSIF modality = 'RTRECORD' THEN
        PERFORM flathr.load_RTRECORD(js);
    END IF;
END;
$$;
