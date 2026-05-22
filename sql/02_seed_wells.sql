-- sql/02_seed_wells.sql
INSERT INTO wells (well_id, name, field_name, region, start_date, operator, status) VALUES
(1, 'Well-301', 'Samotlor', 'Khanty-Mansiysk', '2021-03-15', 'NorthOil', 'active'),
(2, 'Well-302', 'Samotlor', 'Khanty-Mansiysk', '2021-06-20', 'NorthOil', 'active'),
(3, 'Well-303', 'Priobskoye', 'Khanty-Mansiysk', '2020-11-05', 'SibNeft', 'active'),
(4, 'Well-304', 'Priobskoye', 'Khanty-Mansiysk', '2022-01-10', 'SibNeft', 'suspended'),
(5, 'Well-305', 'Yamburg', 'Yamalo-Nenets', '2022-08-30', 'ArcticGas', 'active');
