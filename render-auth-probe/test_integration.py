import unittest
from integration import Application, bank_from_cells, parse_screen_row, single_code

class AccountReadTests(unittest.TestCase):
    def test_screen_numeric_type_preserves_account_leading_zeros(self):
        result=bank_from_cells('0001\n123','1\n0000123','テスト')
        self.assertEqual(result['kind'],'1')
        self.assertEqual(result['number'],'0000123')

    def test_unsupported_or_ambiguous_fields_fail_closed(self):
        for bank,account in [('0001\n123','3\n0000123'),('0001 0002\n123','1\n0000123'),('0001\n123','1\n0123'),('0001\n123','普通 当座\n0000123')]:
            self.assertEqual(bank_from_cells(bank,account,'テスト'),{})

    def test_checking_account_type(self):
        self.assertEqual(bank_from_cells('0001\n123','2\n0000123','テスト')['kind'],'2')

    def test_rendered_bank_codes_are_unambiguous(self):
        self.assertEqual(single_code('テスト銀行 (0001)',4),'0001')
        self.assertEqual(single_code('テスト支店 (012)',3),'012')
        self.assertEqual(single_code('0001 / 0002',4),'')
        self.assertEqual(single_code('テスト銀行',4),'')

    def test_export_does_not_include_financial_fields(self):
        a=Application('0013','テスト','正常完了','2026-12-01T00:00:00.000Z',{'number':'0000123','holder':'テスト'})
        self.assertEqual(set(a.public()),{'code','name','status','submittedAt'})
        self.assertEqual(a.public()['code'],'0013')
        self.assertNotIn('0000123',repr(a))

if __name__=='__main__':
    unittest.main()
