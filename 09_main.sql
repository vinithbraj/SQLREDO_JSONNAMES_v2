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
           OR UPPER(json_value->>'Modality') = UPPER(p_modality)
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
           OR UPPER(json_value->>'Modality') = UPPER(p_modality)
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

-- Use CALL for chunked commits; PostgreSQL functions cannot issue COMMIT.
CREATE OR REPLACE PROCEDURE flathr.load_all_commit_every(
    p_modality     TEXT DEFAULT NULL,
    p_limit        INT  DEFAULT NULL,
    p_commit_every INT  DEFAULT 5000
)
LANGUAGE plpgsql AS $$
DECLARE
    rec RECORD;
    total_rows INT;
    processed INT := 0;
    batch_size INT;
    batch_count INT;
    last_id BIGINT;
    commit_every INT := GREATEST(COALESCE(p_commit_every, 5000), 1);
    current_modality TEXT;
BEGIN
    SELECT COUNT(*) INTO total_rows
    FROM (
        SELECT 1
        FROM public.extradicomtags
        WHERE p_modality IS NULL
           OR UPPER(json_value->>'Modality') = UPPER(p_modality)
        ORDER BY id
        LIMIT p_limit
    ) t;

    RAISE NOTICE
        'Starting chunked ingestion: % records (modality=% limit=% commit_every=%)',
        total_rows,
        COALESCE(p_modality, 'ALL'),
        COALESCE(p_limit::TEXT, 'NONE'),
        commit_every;

    WHILE processed < total_rows LOOP
        batch_size := LEAST(commit_every, total_rows - processed);
        batch_count := 0;

        FOR rec IN
            SELECT
                e.id,
                e.json_value->>'Modality' AS modality
            FROM public.extradicomtags e
            WHERE (last_id IS NULL OR e.id > last_id)
              AND (
                  p_modality IS NULL
                  OR UPPER(e.json_value->>'Modality') = UPPER(p_modality)
              )
            ORDER BY e.id
            LIMIT batch_size
        LOOP
            current_modality := COALESCE(rec.modality, 'UNKNOWN');

            BEGIN
                PERFORM flathr.load_one(rec.id);
            EXCEPTION WHEN OTHERS THEN
                RAISE NOTICE
                    'Error | id=% | modality=% | %',
                    rec.id,
                    current_modality,
                    SQLERRM;
            END;

            last_id := rec.id;
            processed := processed + 1;
            batch_count := batch_count + 1;
        END LOOP;

        IF batch_count = 0 THEN
            EXIT;
        END IF;

        COMMIT;

        RAISE NOTICE
            'Committed: % / % records | last id=% | last modality=%',
            processed,
            total_rows,
            last_id,
            current_modality;
    END LOOP;

    RAISE NOTICE
        'Chunked ingestion completed: % records (modality=% limit=% commit_every=%)',
        processed,
        COALESCE(p_modality, 'ALL'),
        COALESCE(p_limit::TEXT, 'NONE'),
        commit_every;
END;
$$;
