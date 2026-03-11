CREATE OR REPLACE FUNCTION flathr.load_all(
    p_modality TEXT DEFAULT NULL,
    p_limit    INT  DEFAULT NULL
)
RETURNS VOID AS $$
DECLARE
    rec RECORD;
    total_rows INT;
    remaining  INT;
    modality   TEXT;
BEGIN
    -- ---------------------------------------------------------
    -- Total rows (respect modality + limit)
    -- ---------------------------------------------------------
    SELECT COUNT(*) INTO total_rows
    FROM (
        SELECT 1
        FROM public.extradicomtags
        WHERE p_modality IS NULL
           OR json_value->>'Modality' = p_modality
        ORDER BY id
        LIMIT p_limit
    ) t;

    remaining := total_rows;

    RAISE NOTICE
        'Starting ingestion: % records (modality=% limit=%)',
        total_rows,
        COALESCE(p_modality, 'ALL'),
        COALESCE(p_limit::TEXT, 'NONE');

    -- ---------------------------------------------------------
    -- Main loop
    -- ---------------------------------------------------------
    FOR rec IN
        SELECT
            id,
            json_value->>'Modality' AS modality
        FROM public.extradicomtags
        WHERE p_modality IS NULL
           OR json_value->>'Modality' = p_modality
        ORDER BY id
        LIMIT p_limit
    LOOP
        modality := COALESCE(rec.modality, 'UNKNOWN');

        BEGIN
            PERFORM flathr.load_one(rec.id);
        EXCEPTION WHEN OTHERS THEN
            RAISE NOTICE
                'Error | id=% | modality=% | %',
                rec.id,
                modality,
                SQLERRM;
        END;

        remaining := remaining - 1;

        -- Progress every 5000 rows
        IF remaining % 5000 = 0 OR remaining = 0 THEN
            RAISE NOTICE
                'Remaining: % / % | last modality=%',
                remaining,
                total_rows,
                modality;
        END IF;
    END LOOP;

    RAISE NOTICE
        'Ingestion completed: % records (modality=% limit=%)',
        total_rows,
        COALESCE(p_modality, 'ALL'),
        COALESCE(p_limit::TEXT, 'NONE');
END;
$$ LANGUAGE plpgsql;
