import unittest
from unittest.mock import patch
import reference_copy as copy


class ReferenceCheck(unittest.TestCase):
    def check_ids(self, src, dst, expected):
        with patch.object(copy, 'schema', return_value=[]), patch.object(
                copy, 'rows', side_effect=[(), src, dst]):
            copy.reconcile(None, None, {'G1', 'G2'}, expected, False)

    def test_staging_only(self):
        self.check_ids([('G1','a'),('G2','b')], [('G1','a'),('G3','c')], 1)

    def test_conflict(self):
        with self.assertRaisesRegex(SystemExit, 'headwords'):
            self.check_ids([('G1','a'),('G2','b')], [('G1','c')], 1)

    def test_source_gap(self):
        with self.assertRaisesRegex(SystemExit, 'unresolved'):
            self.check_ids([('G1','a')], [('G1','a')], 1)

    def test_count_changed(self):
        with self.assertRaisesRegex(SystemExit, 'count'):
            self.check_ids([('G1','a'),('G2','b')], [], 1)


class PageCheck(unittest.TestCase):
    def test_retry_same_boundary(self):
        first=[(i,) for i in range(32)]
        timeout=copy.pymysql.err.OperationalError(3024, 'timeout')
        with patch.object(copy,'rows',side_effect=[first,timeout,[(34,)]]) as read:
            self.assertEqual(list(copy.pages(None,'SELECT id FROM t','id',32,'test')),
                             [first,[(34,)]])
            self.assertEqual([call.args[2] for call in read.call_args_list],
                             [(32,), (31,32), (31,16)])

    def test_stop_at_minimum(self):
        timeout=copy.pymysql.err.OperationalError(3024, 'timeout')
        with patch.object(copy,'rows',side_effect=timeout):
            with self.assertRaises(copy.pymysql.err.OperationalError):
                list(copy.pages(None,'SELECT id FROM t','id',16,'test'))
