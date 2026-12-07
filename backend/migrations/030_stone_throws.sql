CREATE TABLE clean_reference_throws (
    ref text PRIMARY KEY,
    sheet text NOT NULL REFERENCES sheets(code),
    stone_set text NOT NULL,
    speed_ms double precision[] NOT NULL CHECK (cardinality(speed_ms) BETWEEN 10 AND 60)
);

CREATE TABLE clearance_throws (
    tag text PRIMARY KEY,
    draw_code text NOT NULL,
    patch_ref text NOT NULL,
    round_number integer NOT NULL CHECK (round_number > 0),
    stone_id text NOT NULL,
    side text NOT NULL CHECK (side IN ('left','right')),
    lane_cm integer NOT NULL,
    from_cm integer NOT NULL,
    to_cm integer NOT NULL CHECK (to_cm > from_cm),
    speed_ms double precision[] NOT NULL CHECK (cardinality(speed_ms) BETWEEN 10 AND 60),
    FOREIGN KEY (draw_code,patch_ref) REFERENCES repair_patches(draw_code,patch_ref),
    UNIQUE (draw_code,patch_ref,round_number,side),
    UNIQUE (draw_code,patch_ref,round_number,stone_id)
);

CREATE TABLE throw_comparisons (
    throw_tag text PRIMARY KEY REFERENCES clearance_throws(tag),
    best_reference text NOT NULL REFERENCES clean_reference_throws(ref),
    distance double precision NOT NULL CHECK (distance >= 0),
    pass_limit double precision NOT NULL CHECK (pass_limit > 0),
    passed boolean NOT NULL,
    samples integer NOT NULL CHECK (samples >= 4),
    training_digest text NOT NULL CHECK (length(training_digest) = 64)
);
