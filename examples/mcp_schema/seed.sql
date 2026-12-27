-- Fictional data packaged with the demo. This script is never served to the model.
INSERT INTO branches VALUES
    (1, 1, 'Hà Nội'), (1, 2, 'Đà Nẵng'), (2, 1, 'Cần Thơ');
INSERT INTO orders VALUES
    (1, 101, 1, 150000, 'Đã giao'),
    (1, 102, 1, 250000, 'Đã giao'),
    (1, 103, 2, 320000, 'Đã giao'),
    (1, 104, 2, 180000, 'Đang giao'),
    (2, 101, 1, 999999, 'Đã giao');
