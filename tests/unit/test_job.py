# SPDX-License-Identifier: GPL-3.0-or-later
"""core/job.py against every mode of the fake engine and against children that break the protocol."""
import os
import tempfile
import textwrap
import time
import unittest

import numpy as np

import assets
from harness import FAKE_ENGINE, python_executable

exchange, job_module = assets.core_module('exchange'), assets.core_module('job')
Job, JobSpec = job_module.Job, job_module.JobSpec
LIMIT = 60


class JobTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='rptest \u00e9 ')
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.output, self.report = self.path('out.rpmesh'), self.path('report.json')

    def path(self, name):
        return os.path.join(self.folder, name)

    def start(self, argv, output=None, **env) -> Job:
        job = Job(JobSpec(argv=argv, report=self.report, output=output, env={**os.environ, **env}))
        self.addCleanup(job.cancel)
        return job

    def engine(self, mode, *options, **env) -> Job:
        co, tris = assets.cube(8)
        exchange.write_mesh(self.path('in.rpmesh'), co, tris, np.arange(0, tris.size + 1, 3))
        argv = [python_executable(), FAKE_ENGINE, '--input', self.path('in.rpmesh'), '--output', self.output,
                '--report', self.report, *options]
        return self.start(argv, self.output, RETOPRO_FAKE_MODE=mode, **env)

    def child(self, code, output=None) -> Job:
        """A child that runs `code`, with `emit(event, **fields)` and `report(**fields)` at hand."""
        intro = f"""
            import json, os, sys, time
            def emit(event, **fields): print(json.dumps(dict(fields, event=event)), flush=True)
            def report(**fields):
                with open({self.report!r}, 'w') as fh: json.dump(dict(schema=1, status='ok', warnings=[], **fields), fh)
            """
        script = self.path('child.py')
        with open(script, 'w', encoding='utf-8') as fh:
            fh.write(textwrap.dedent(intro) + textwrap.dedent(code))
        return self.start([python_executable(), script], output)

    def assert_failed(self, job, *texts, code=None):
        self.assertEqual(job.wait(LIMIT), Job.FAILED, job.log)
        for text in texts:
            self.assertIn(text, job.error)
        if code:
            self.assertEqual(job.error_code, code)
        self.assertIsNone(job.report)
        self.assertFalse(job.partial)

    def test_ok(self):
        job, seen = self.engine('ok', '--target-quads', '600'), []
        self.assertEqual(job.state, Job.RUNNING)
        limit = time.monotonic() + LIMIT
        while job.state == Job.RUNNING and time.monotonic() < limit:
            job.poll()
            seen.append(job.progress)
            time.sleep(.001)
        self.assertEqual(job.state, Job.DONE, job.error)
        self.assertEqual(seen, sorted(seen))
        self.assertEqual((job.progress, job.partial, job.error, job.error_code), (1.0, False, '', ''))
        self.assertTrue(job.started)
        self.assertIn('loop', job.capabilities)
        self.assertEqual(job.report['fit']['target'], 600)
        self.assertEqual(len(exchange.read_mesh(self.output)[2]) - 1, job.report['output']['faces'])
        self.assertIn('This line is log text', job.log)
        self.assertGreater(job.elapsed, 0)
        self.assertFalse(job.poll(), 'nothing changes after the end')
        job.cancel()
        self.assertEqual(job.state, Job.DONE, 'cancel after the end does nothing')

    def test_partial(self):
        job = self.engine('partial')
        self.assertEqual(job.wait(LIMIT), Job.DONE, job.error)
        self.assertTrue(job.partial)
        self.assertEqual(job.report['status'], 'incomplete')
        self.assertIn('low_coverage', [w['code'] for w in job.warnings])

    def test_gaps(self):
        job = self.engine('gaps')
        self.assertEqual(job.wait(LIMIT), Job.DONE, job.error)
        self.assertFalse(job.partial)
        self.assertEqual([w['code'] for w in job.warnings], ['low_coverage'], 'once, not from the event and the report')

    def test_unfollowed(self):
        exchange.write_guides(self.path('g.rpguides'), assets.cube_strokes())
        job = self.engine('unfollowed', '--guides', self.path('g.rpguides'))
        self.assertEqual(job.wait(LIMIT), Job.DONE, job.error)
        self.assertEqual([s['status'] for s in job.report['strokes']], ['not_followed'])
        self.assertIn('strokes_not_followed', [w['code'] for w in job.warnings])

    def test_slow_ends_well(self):
        job = self.engine('slow', RETOPRO_FAKE_SECONDS='0.3')
        self.assertEqual(job.wait(LIMIT), Job.DONE, job.error)

    def test_error_event_gives_the_message(self):
        self.assert_failed(self.engine('error'), 'No solve produced a face', code='empty_result')

    @unittest.skipIf(os.name == 'nt', 'no signals')
    def test_crash_names_the_signal(self):
        job = self.engine('crash')
        self.assert_failed(job, 'crashed', 'SIGUSR1')
        self.assertIn('about to crash', job.log)

    def test_no_done(self):
        self.assert_failed(self.engine('no_done'))

    def test_no_start(self):
        job = self.engine('no_start')
        self.assert_failed(job, code='not_started')
        self.assertFalse(job.started)

    def test_old_protocol(self):
        job = self.engine('old_protocol')
        self.assert_failed(job)
        self.assertNotEqual(job.error_code, 'not_started', 'it did start: the advice for a blocked engine is wrong')

    def test_usage_error(self):
        job = self.engine('ok', '--no-such-option', '1')
        self.assert_failed(job, code='usage')
        self.assertTrue(job.started)

    def test_command_that_does_not_exist(self):
        job = self.start([self.path('nothing')])
        self.assertEqual(job.state, Job.FAILED, 'at once, without raising')
        self.assert_failed(job, code='not_started')
        self.assertEqual(job.log, '')
        job.cancel()
        self.assertFalse(job.poll())

    @unittest.skipIf(os.name == 'nt', 'no executable bit')
    def test_command_that_is_not_executable(self):
        with open(self.path('plain'), 'w') as fh:
            fh.write('text')
        self.assert_failed(self.start([self.path('plain')]), code='not_started')

    def test_cancel_kills_quickly(self):
        job = self.engine('slow')
        limit = time.monotonic() + LIMIT
        while job.progress < .06 and time.monotonic() < limit:
            job.poll()
            time.sleep(.01)
        self.assertEqual(job.state, Job.RUNNING, job.error)
        self.assertEqual(job.wait(.05), Job.RUNNING, 'wait returns at its timeout')
        began = time.monotonic()
        job.cancel()
        self.assertLess(time.monotonic() - began, 2)
        self.assertEqual(job.state, Job.CANCELLED)
        self.assertEqual((job.error, job.report), ('', None))
        self.assertFalse(os.path.exists(self.report))

    @unittest.skipIf(os.name == 'nt', 'terminate() cannot be ignored there')
    def test_cancel_kills_a_child_that_ignores_sigterm(self):
        job = self.child(f"""
            import signal
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            emit('start', protocol=1, pid=os.getpid())
            time.sleep({LIMIT})
            """)
        limit = time.monotonic() + LIMIT
        while not job.started and time.monotonic() < limit:
            job.poll()
            time.sleep(.01)
        self.assertTrue(job.started)
        began = time.monotonic()
        job.cancel(grace=.2)
        self.assertEqual(job.state, Job.CANCELLED)
        self.assertGreater(time.monotonic() - began, .15)
        self.assertLess(time.monotonic() - began, 3)

    def test_ten_thousand_lines_on_stderr(self):
        job = self.engine('ok', RETOPRO_FAKE_STDERR='10000')
        self.assertEqual(job.wait(LIMIT), Job.DONE, job.error)
        lines = job.log.splitlines()
        self.assertLessEqual(len(lines), 200)
        self.assertTrue(any('line 9999' in line for line in lines), 'the last lines are kept')

    def test_stderr_that_never_stops_does_not_block_poll(self):
        job = self.child("""
            emit('start', protocol=1)
            while True: sys.stderr.write('x' * 1000 + '\\n')
            """)
        for _ in range(20):
            began = time.monotonic()
            job.poll()
            self.assertLess(time.monotonic() - began, 1)
            time.sleep(.01)
        job.cancel()
        self.assertEqual(job.state, Job.CANCELLED)

    def test_text_between_events(self):
        job = self.child("""
            sys.stdout.write('Blender says something without a newline')
            sys.stdout.write('\\n' + json.dumps(dict(event='start', protocol=1, tool='x')) + '\\n')
            print('{ not json'); print('[1, 2]'); print('{"no": "event"}'); print('')
            emit('later', anything=1)
            emit('progress', progress=0.5, message='Half', extra='ignored')
            emit('progress', progress=0.2, message='Back')
            sys.stdout.buffer.write(b'\\xff\\xfe broken utf-8\\n')
            report(); emit('done', progress=1.0, message='Done', status='ok')
            """)
        self.assertEqual(job.wait(LIMIT), Job.DONE, job.error)
        self.assertIn('without a newline', job.log)
        self.assertIn('not json', job.log)

    def test_progress_never_goes_down(self):
        job = self.child(f"""
            emit('start', protocol=1)
            emit('progress', progress=0.5, message='Half')
            emit('progress', progress=0.2, message='Back')
            time.sleep({LIMIT})
            """)
        limit = time.monotonic() + LIMIT
        while job.message != 'Back' and time.monotonic() < limit:
            job.poll()
            time.sleep(.01)
        self.assertEqual((job.message, job.progress), ('Back', .5))

    def test_success_needs_all_four_conditions(self):
        done = "emit('start', protocol=1); {}; emit('done', progress=1.0, message='Done', status='ok'); sys.exit({})"
        self.assert_failed(self.child(done.format('pass', 0)))                                        # no report
        self.assert_failed(self.child(done.format(f"open({self.report!r}, 'w').write('{{')", 0)))     # damaged report
        os.remove(self.report)
        self.assert_failed(self.child(done.format('report()', 0), output=self.path('missing')))       # no output
        self.assert_failed(self.child(done.format('report()', 7)), 'exited with code 7')
        self.assertEqual(self.child(done.format('report()', 0)).wait(LIMIT), Job.DONE)

    def test_child_gets_its_own_session(self):
        if os.name == 'nt':
            self.skipTest('POSIX only')
        job = self.child("""
            emit('start', protocol=1); report(session=os.getsid(0))
            emit('done', progress=1.0, message='Done', status='ok')
            """)
        self.assertEqual(job.wait(LIMIT), Job.DONE, job.error)
        self.assertNotEqual(job.report['session'], os.getsid(0))

    def test_job_error_is_an_exception_with_its_text(self):
        self.assertEqual(str(job_module.JobError('Text for the user')), 'Text for the user')


if __name__ == '__main__':
    unittest.main()
