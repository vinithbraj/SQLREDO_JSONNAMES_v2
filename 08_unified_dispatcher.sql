SET search_path TO flathr, public;

-- ============================================================
-- Unified dispatcher
-- ============================================================

-- Generic non-RT PACS loader: only fills Patient/Study/Series/Instance.
CREATE OR REPLACE FUNCTION flathr.load_GenericDICOM(js JSONB)
RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE
    pid TEXT;
    study_uid TEXT;
    series_uid TEXT;
BEGIN
    IF js IS NULL THEN
        RETURN;
    END IF;

    IF js->>'SOPInstanceUID' IS NULL THEN
        RETURN;
    END IF;

    pid := flathr.ensure_patient(js);
    study_uid := flathr.ensure_study(js, pid);
    series_uid := flathr.ensure_series(js, study_uid);

    PERFORM flathr.ensure_instance(js, series_uid);
END;
$$;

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

    modality := UPPER(js->>'Modality');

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

    ELSE
        PERFORM flathr.load_GenericDICOM(js);
    END IF;
END;
$$;
