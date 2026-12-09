from durbin.protocol import Edge, crc16, edge_of, lost_messages, parse_line

# Lines captured from the controller on the vehicle computer, 2026-12-09.
REAL = [
    b'D1,3838022027,35209,MANIFEST,1,1.1.0,RMT+MCPWM+IMURAW+IMUT,5000,0,2,4,0,0,c7cb',
    b'D1,3838022027,35228,CLOCK,7,293380001,1c53',
    b'D1,3838022027,35190,ERROR,invalid_command,4fe3',
]


def test_real_lines_pass_their_checksum():
    records = [parse_line(line) for line in REAL]
    assert [r.kind for r in records] == ['MANIFEST', 'CLOCK', 'ERROR']
    assert records[1].fields == ('7', '293380001') and records[1].boot == 3838022027


def test_a_damaged_line_is_refused():
    assert parse_line(REAL[1].replace(b'293380001', b'293380002')) is None
    assert parse_line(b'D1,1,2,CLOCK') is None and parse_line(b'noise') is None
    assert parse_line(b'D1,x,2,CLOCK,1,zzzz') is None


def line(boot, message, kind, fields):
    body = f'D1,{boot},{message},{kind},{fields}'.encode()
    return body + f',{crc16(body):04x}'.encode()


def test_edge_fields():
    record = parse_line(line(9, 1, 'EDGE', 'L,0,123456,99'))
    assert edge_of(record) == Edge('L', False, 123456)
    assert edge_of(parse_line(REAL[1])) is None


def test_lost_messages_counts_gaps_per_boot():
    records = [parse_line(line(1, n, 'CLOCK', '0,0')) for n in (1, 2, 5, 6)]
    records += [parse_line(line(2, 1, 'CLOCK', '0,0'))]
    assert lost_messages(records) == 2
