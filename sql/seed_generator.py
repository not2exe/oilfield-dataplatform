# sql/seed_generator.py
import os
import random
from datetime import date, datetime, timedelta

random.seed(42)

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
START = date(2025, 10, 1)


def num(value, nd=2):
    return f"{round(value, nd):.{nd}f}"


def write_sql(filename, header, rows_sql):
    path = os.path.join(OUT_DIR, filename)
    with open(path, "w") as f:
        f.write(f"-- sql/{filename}\n")
        f.write(header.rstrip() + "\n")
        f.write(",\n".join(rows_sql) + ";\n")


WELLS = [
    (1, "Well-301", "Samotlor", "Khanty-Mansiysk", "2021-03-15", "NorthOil", "active"),
    (2, "Well-302", "Samotlor", "Khanty-Mansiysk", "2021-06-20", "NorthOil", "active"),
    (3, "Well-303", "Priobskoye", "Khanty-Mansiysk", "2020-11-05", "SibNeft", "active"),
    (4, "Well-304", "Priobskoye", "Khanty-Mansiysk", "2022-01-10", "SibNeft", "suspended"),
    (5, "Well-305", "Yamburg", "Yamalo-Nenets", "2022-08-30", "ArcticGas", "active"),
]
OIL_BASE = {1: 52.0, 2: 47.0, 3: 61.0, 5: 55.0}


def gen_wells():
    rows = [
        f"({wid}, '{name}', '{field}', '{region}', '{sd}', '{op}', '{st}')"
        for wid, name, field, region, sd, op, st in WELLS
    ]
    write_sql(
        "02_seed_wells.sql",
        "INSERT INTO wells (well_id, name, field_name, region, start_date, operator, status) VALUES",
        rows,
    )


def gen_production_and_targets():
    prod_rows, target_rows = [], []
    for wid, *_rest, status in WELLS:
        for d in range(30):
            day = START + timedelta(days=d)
            if status == "suspended":
                prod_rows.append(
                    f"({wid}, '{day}', 0, 0, 0, 0, 0, NULL, NULL)"
                )
                target_rows.append(f"({wid}, '{day}', 0)")
                continue
            base = OIL_BASE[wid]
            oil = max(0.0, base + random.gauss(0, base * 0.08))
            gas = oil * random.uniform(180, 220)
            water = oil * random.uniform(0.3, 0.6)
            energy = oil * random.uniform(40, 55) + random.gauss(0, 50)
            downtime = max(0.0, random.gauss(0.4, 0.6))
            temp = random.uniform(82, 94)
            pressure = random.uniform(105, 140)
            prod_rows.append(
                f"({wid}, '{day}', {num(oil)}, {num(gas)}, {num(water)}, "
                f"{num(energy)}, {num(downtime)}, {num(temp)}, {num(pressure)})"
            )
            target_rows.append(f"({wid}, '{day}', {num(oil)})")
    write_sql(
        "03_seed_production.sql",
        "INSERT INTO production (well_id, date, oil_ton, gas_m3, water_m3, "
        "energy_kwh, downtime_hours, temperature, pressure) VALUES",
        prod_rows,
    )
    write_sql(
        "05_seed_targets.sql",
        "INSERT INTO well_targets (well_id, date, daily_oil_ton) VALUES",
        target_rows,
    )


def gen_telemetry():
    rows = []
    for wid in (1, 2):
        oil_hourly = OIL_BASE[wid] / 24.0
        for h in range(24):
            ts = datetime(2025, 10, 1, h, 0, 0)
            rpm = random.uniform(2800, 3200)
            current = random.uniform(40, 60)
            p_in = random.uniform(20, 35)
            p_out = random.uniform(110, 140)
            temp = random.uniform(80, 92)
            vib = random.uniform(0.5, 1.5)
            flow = oil_hourly * random.uniform(0.9, 1.1) * 24
            rows.append(
                f"({wid}, '{ts}', {num(rpm)}, {num(current)}, {num(p_in)}, "
                f"{num(p_out)}, {num(temp)}, {num(vib)}, {num(flow)})"
            )
    write_sql(
        "04_seed_telemetry.sql",
        "INSERT INTO well_telemetry (well_id, timestamp, pump_speed_rpm, pump_current, "
        "pressure_in, pressure_out, temperature, vibration, oil_flow_rate) VALUES",
        rows,
    )


PUMPS = [
    (1, 1, "ESP", "2021-03-20", "Baker Hughes", "REDA-500"),
    (2, 2, "ESP", "2021-06-25", "Schlumberger", "SLB-450"),
    (3, 3, "PCP", "2020-11-10", "Borets", "PCP-300"),
    (4, 4, "ESP", "2022-01-15", "Baker Hughes", "REDA-400"),
    (5, 5, "PCP", "2022-09-05", "Borets", "PCP-350"),
]
FAILING_PUMPS = (1, 3, 5)


def gen_pumps():
    pump_rows = [
        f"({pid}, {wid}, '{ptype}', '{inst}', '{man}', '{model}')"
        for pid, wid, ptype, inst, man, model in PUMPS
    ]
    write_sql(
        "06_seed_pumps.sql",
        "INSERT INTO pumps (pump_id, well_id, type, install_date, manufacturer, model) VALUES",
        pump_rows,
    )

    sensor_rows = []
    total_hours = 72
    for pid in FAILING_PUMPS:
        for h in range(total_hours):
            ts = datetime(2025, 10, 1) + timedelta(hours=h)
            drift = h / (total_hours - 1)
            vib = 1.0 + 3.5 * drift + random.gauss(0, 0.15)
            temp = 70.0 + 25.0 * drift + random.gauss(0, 0.8)
            current = random.uniform(42, 58) + 6 * drift
            rpm = random.uniform(2900, 3100) - 80 * drift
            pressure = random.uniform(100, 130)
            sensor_rows.append(
                f"({pid}, '{ts}', {num(temp)}, {num(vib)}, {num(current)}, "
                f"{num(rpm)}, {num(pressure)})"
            )

    failures = [
        (1, "2025-10-04 06:00:00", "bearing_wear", 12.5),
        (3, "2025-10-04 09:30:00", "overheating", 8.0),
        (5, "2025-10-04 14:15:00", "vibration_fault", 15.0),
    ]
    failure_rows = [
        f"({pid}, '{fd}', '{ftype}', {num(dt)})" for pid, fd, ftype, dt in failures
    ]

    with open(os.path.join(OUT_DIR, "06_seed_pumps.sql"), "a") as f:
        f.write(
            "\nINSERT INTO pump_sensors (pump_id, timestamp, temperature, vibration, "
            "current, rpm, pressure) VALUES\n"
        )
        f.write(",\n".join(sensor_rows) + ";\n")
        f.write(
            "\nINSERT INTO pump_failures (pump_id, failure_date, failure_type, "
            "downtime_hours) VALUES\n"
        )
        f.write(",\n".join(failure_rows) + ";\n")


DRIVERS = [
    (1, "Ivan Petrov", 12, "Khanty-Mansiysk"),
    (2, "Sergey Volkov", 8, "Khanty-Mansiysk"),
    (3, "Andrey Smirnov", 20, "Yamalo-Nenets"),
    (4, "Dmitry Kozlov", 5, "Khanty-Mansiysk"),
    (5, "Pavel Orlov", 15, "Yamalo-Nenets"),
    (6, "Nikolay Sokolov", 3, "Khanty-Mansiysk"),
    (7, "Mikhail Lebedev", 18, "Yamalo-Nenets"),
    (8, "Alexey Morozov", 9, "Khanty-Mansiysk"),
]
VEHICLES = [
    (1, "X123AO86", 25.0, "diesel"),
    (2, "Y456BP86", 20.0, "diesel"),
    (3, "Z789CK89", 30.0, "gas"),
    (4, "A234DM86", 15.0, "diesel"),
    (5, "B567EH89", 28.0, "gas"),
    (6, "C890FT86", 22.0, "diesel"),
]
WEATHER = ["clear", "rain", "snow", "fog"]
WEATHER_DELAY = {"clear": 0.5, "rain": 2.5, "snow": 5.0, "fog": 3.0}
DESTINATIONS = ["Refinery-Omsk", "Refinery-Tyumen", "Terminal-Surgut", "Depot-Nizhnevartovsk"]


def gen_deliveries():
    driver_rows = [
        f"({did}, '{name}', {exp}, '{region}')" for did, name, exp, region in DRIVERS
    ]
    vehicle_rows = [
        f"({vid}, '{plate}', {num(cap)}, '{fuel}')"
        for vid, plate, cap, fuel in VEHICLES
    ]

    delivery_rows = []
    for i in range(30):
        day = START + timedelta(days=random.randint(0, 13))
        driver_id = random.randint(1, len(DRIVERS))
        vehicle_id = random.randint(1, len(VEHICLES))
        capacity = VEHICLES[vehicle_id - 1][2]
        volume = random.uniform(5, capacity)
        distance = random.uniform(50, 600)
        product = random.choice(["oil", "gas"])
        weather = random.choice(WEATHER)
        cost = distance * random.uniform(1.5, 3.0) + volume * random.uniform(2, 5)
        delay = max(0.0, random.gauss(WEATHER_DELAY[weather], 1.0) + distance / 400)
        source = WELLS[random.randint(0, 4)][2]
        destination = random.choice(DESTINATIONS)
        delivery_rows.append(
            f"('{day}', '{source}', '{destination}', '{product}', {num(volume)}, "
            f"{num(cost)}, {num(delay)}, {num(distance)}, '{weather}', "
            f"{driver_id}, {vehicle_id})"
        )

    write_sql(
        "07_seed_deliveries.sql",
        "INSERT INTO drivers (driver_id, name, experience_years, region) VALUES",
        driver_rows,
    )
    with open(os.path.join(OUT_DIR, "07_seed_deliveries.sql"), "a") as f:
        f.write(
            "\nINSERT INTO vehicles (vehicle_id, plate_number, capacity_ton, fuel_type) VALUES\n"
        )
        f.write(",\n".join(vehicle_rows) + ";\n")
        f.write(
            "\nINSERT INTO deliveries (date, source, destination, product_type, volume_ton, "
            "cost_usd, delay_hours, distance_km, weather_conditions, driver_id, vehicle_id) VALUES\n"
        )
        f.write(",\n".join(delivery_rows) + ";\n")


STATIONS = [
    (1, "Station Samotlor", 61.10, 76.80),
    (2, "Station Priobskoye", 61.45, 70.20),
    (3, "Station Yamburg", 67.98, 75.10),
    (4, "Station Surgut", 61.25, 73.42),
    (5, "Station Nizhnevartovsk", 60.94, 76.55),
    (6, "Station Noyabrsk", 63.20, 75.45),
]


def gen_stations():
    rows = []
    for sid, name, lat, lon in STATIONS:
        flow = random.uniform(500, 2000)
        rows.append(f"({sid}, '{name}', {lat}, {lon}, {num(flow)})")
    write_sql(
        "08_seed_stations.sql",
        "INSERT INTO oil_stations (station_id, station_name, latitude, longitude, "
        "oil_flow_per_day) VALUES",
        rows,
    )


if __name__ == "__main__":
    gen_wells()
    gen_production_and_targets()
    gen_telemetry()
    gen_pumps()
    gen_deliveries()
    gen_stations()
    print("seed files written to", OUT_DIR)
