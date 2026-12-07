"""Small synthetic clean runs at 10 Hz for two curling sheets."""
BASE = [2.90, 2.73, 2.57, 2.40, 2.25, 2.09, 1.94, 1.79, 1.66, 1.52, 1.40, 1.29]


def seed(conn):
    conn.execute("INSERT INTO sheets(code,length_cm,width_cm) VALUES ('ICE-B11',4570,495),('ICE-A08',4570,475) "
                 "ON CONFLICT DO NOTHING")
    for i in range(8):
        speeds = [round(speed + (i - 4) * .008 + ((j + i) % 3 - 1) * .005, 3) for j, speed in enumerate(BASE)]
        conn.execute(
            "INSERT INTO clean_reference_throws(ref,sheet,stone_set,speed_ms) "
            "VALUES (%s,'ICE-B11','GRANITE-R5',%s) ON CONFLICT DO NOTHING",
            (f"CLEAN-B11-{i+1}", speeds),
        )
