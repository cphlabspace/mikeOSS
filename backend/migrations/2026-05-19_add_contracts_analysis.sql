-- Contracts feature: add `analysis` JSONB column so we can persist the full
-- multi-column LLM output (Commercial Agreement Review by default) without
-- duplicating the tabular_reviews schema.
--
-- Shape of the stored payload (see backend/src/lib/contractExtract.ts):
--   {
--     "workflow_id":   "builtin-commercial-agreement",
--     "model":         "<model name>",
--     "generated_at":  "<iso timestamp>",
--     "columns": [
--       { "index": 0, "name": "Parties", "format": "bulleted_list",
--         "summary": "...", "flag": "green|yellow|red|grey", "reasoning": "..." },
--       ...
--     ]
--   }
--
-- Always nullable: contracts created before this migration ran (or contracts
-- whose extraction failed) keep `analysis = NULL`.

alter table public.contracts
    add column if not exists analysis jsonb;
