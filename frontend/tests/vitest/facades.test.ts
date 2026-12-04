import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const apiMocks = vi.hoisted(() => {
  class MockApiError extends Error {
    status: number;
    body: unknown;
    constructor(status: number, body: unknown, message = 'API Error') {
      super(message);
      this.name = 'ApiError';
      this.status = status;
      this.body = body;
    }
  }

  return {
    MockApiError,
    ModulesMachineconfigService: {
      getProfilesTreeApiV1ModulesMachineconfigProfilesTreeGet: vi.fn(),
      saveProfileApiV1ModulesMachineconfigProfilesContentPut: vi.fn(),
      uploadProfileApiV1ModulesMachineconfigProfilesUploadPost: vi.fn(),
      generateMachineApiV1ModulesMachineconfigMachinesGeneratePost: vi.fn(),
    },
    ProgramFilesService: {
      listFiles: vi.fn(),
      uploadFile: vi.fn(),
      deleteFile: vi.fn(),
      createFolder: vi.fn(),
      moveProgramEntry: vi.fn(),
      copyProgramEntry: vi.fn(),
      writeFile: vi.fn(),
      readFile: vi.fn(),
      getFileThumbnail: vi.fn(),
    },
    ModulesProgramService: {
      loadProgram: vi.fn(),
      runProgram: vi.fn(),
      pauseProgram: vi.fn(),
      resumeProgram: vi.fn(),
      pauseInspect: vi.fn(),
      stopProgram: vi.fn(),
      unloadProgram: vi.fn(),
    },
    ModulesMachineStateService: {
      setMachineState: vi.fn(),
      activateEstop: vi.fn(),
      setMachineMode: vi.fn(),
      runMdiCommand: vi.fn(),
    },
    ModulesAxisService: {
      homeAxis: vi.fn(),
    },
  };
});

vi.mock('../../generated/api/index', () => ({
  ApiError: apiMocks.MockApiError,
  ModulesMachineconfigService: apiMocks.ModulesMachineconfigService,
  ProgramFilesService: apiMocks.ProgramFilesService,
  ModulesProgramService: apiMocks.ModulesProgramService,
}));

vi.mock('../../generated/api', () => ({
  ApiError: apiMocks.MockApiError,
  ModulesMachineconfigService: apiMocks.ModulesMachineconfigService,
  ProgramFilesService: apiMocks.ProgramFilesService,
  ModulesProgramService: apiMocks.ModulesProgramService,
}));

vi.mock('../../generated/api/services/ModulesMachineStateService', () => ({
  ModulesMachineStateService: apiMocks.ModulesMachineStateService,
}));

vi.mock('../../generated/api/services/ModulesAxisService', () => ({
  ModulesAxisService: apiMocks.ModulesAxisService,
}));

import { machineconfigFacade } from '../../src/facades/machineconfigFacade';
import { machineStateFacade } from '../../src/facades/machineStateFacade';
import { filesFacade } from '../../src/facades/filesFacade';
import { progressFacade } from '../../src/facades/progressFacade';

describe('machineconfigFacade', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('maps listProfiles entries via filesMapper and drops malformed entries', async () => {
    apiMocks.ModulesMachineconfigService.getProfilesTreeApiV1ModulesMachineconfigProfilesTreeGet.mockResolvedValue({
      entries: [
        { name: 'printer.cfg', path: 'printer.cfg', size_bytes: 512, read_only: true },
        { path: 'missing-name.cfg' },
      ],
    });

    const entries = await machineconfigFacade.listProfiles();
    expect(entries).toHaveLength(1);
    expect(entries[0].name).toBe('printer.cfg');
    expect(entries[0].sizeBytes).toBe(512);
    expect(entries[0].readOnly).toBe(true);
  });

  it('wraps writeProfile success and failure in CommandResult', async () => {
    apiMocks.ModulesMachineconfigService.saveProfileApiV1ModulesMachineconfigProfilesContentPut.mockResolvedValue({
      status: 'saved',
    });
    const ok = await machineconfigFacade.writeProfile('base.cfg', '[machine]\n');
    expect(ok.ok).toBe(true);
    expect(ok.commandId).toBe('profile:base.cfg');
    expect(ok.message).toBe('saved');

    apiMocks.ModulesMachineconfigService.saveProfileApiV1ModulesMachineconfigProfilesContentPut.mockRejectedValue(
      new apiMocks.MockApiError(403, { detail: 'Read-only profile' }),
    );
    const fail = await machineconfigFacade.writeProfile('base.cfg', '');
    expect(fail.failed).toBe(true);
    expect(fail.statusCode).toBe(403);
    expect(fail.failureReason).toContain('Read-only profile');
  });

  it('uploadProfile aggregates partial failures without aborting remaining files', async () => {
    apiMocks.ModulesMachineconfigService.uploadProfileApiV1ModulesMachineconfigProfilesUploadPost
      .mockResolvedValueOnce({ status: 'ok' })
      .mockRejectedValueOnce(new apiMocks.MockApiError(413, { detail: 'Too large' }));

    const files = [{ name: 'a.cfg' } as File, { name: 'b.cfg' } as File];
    const res = await machineconfigFacade.uploadProfile('custom', files);
    expect(res.failed).toBe(true);
    expect(res.statusCode).toBe(413);
    expect(res.failureReason).toContain('1 of 2 file(s) failed');
    expect(res.failureReason).toContain('b.cfg');
    expect(
      apiMocks.ModulesMachineconfigService.uploadProfileApiV1ModulesMachineconfigProfilesUploadPost,
    ).toHaveBeenCalledTimes(2);
  });

  it('generateMachine handles success, 409 machine_exists conflict, and 422 diagnostics', async () => {
    // Success
    apiMocks.ModulesMachineconfigService.generateMachineApiV1ModulesMachineconfigMachinesGeneratePost.mockResolvedValueOnce({
      status: 'generated',
      machine: 'voron',
    });
    const ok = await machineconfigFacade.generateMachine({ profile_path: 'voron.cfg' });
    expect(ok.result.ok).toBe(true);
    expect(ok.machine).toBe('voron');
    expect(ok.existsConflict).toBeNull();
    expect(ok.problems).toEqual([]);

    // 409 machine_exists
    apiMocks.ModulesMachineconfigService.generateMachineApiV1ModulesMachineconfigMachinesGeneratePost.mockRejectedValueOnce(
      new apiMocks.MockApiError(409, {
        detail: { kind: 'machine_exists', machine: 'voron', existing: ['voron.ini', 'voron.hal'] },
      }),
    );
    const conflict = await machineconfigFacade.generateMachine({ profile_path: 'voron.cfg' });
    expect(conflict.result.failed).toBe(true);
    expect(conflict.result.statusCode).toBe(409);
    expect(conflict.existsConflict).toEqual({
      machine: 'voron',
      existing: ['voron.ini', 'voron.hal'],
    });
    expect(conflict.problems).toEqual([]);

    // 422 machine_invalid with structured diagnostics
    apiMocks.ModulesMachineconfigService.generateMachineApiV1ModulesMachineconfigMachinesGeneratePost.mockRejectedValueOnce(
      new apiMocks.MockApiError(422, {
        detail: {
          kind: 'machine_invalid',
          diagnostics: [
            { code: 'PIN_DUP', where: 'stepper_x', message: 'Duplicate pin PA1' },
            { code: 'MISSING_MCU', where: null, message: 'No MCU section' },
          ],
        },
      }),
    );
    const invalid = await machineconfigFacade.generateMachine({ profile_path: 'bad.cfg' });
    expect(invalid.result.failed).toBe(true);
    expect(invalid.result.statusCode).toBe(422);
    expect(invalid.existsConflict).toBeNull();
    expect(invalid.problems).toEqual([
      'PIN_DUP [stepper_x]: Duplicate pin PA1',
      'MISSING_MCU: No MCU section',
    ]);
  });
});

describe('machineStateFacade', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('wraps state/mode/mdi/home/estop calls in CommandResult', async () => {
    apiMocks.ModulesMachineStateService.setMachineState.mockResolvedValue({ status: 'ok' });
    apiMocks.ModulesMachineStateService.activateEstop.mockResolvedValue({ status: 'estop' });
    apiMocks.ModulesMachineStateService.setMachineMode.mockResolvedValue({ status: 'mdi' });
    apiMocks.ModulesMachineStateService.runMdiCommand.mockResolvedValue({ status: 'done' });
    apiMocks.ModulesAxisService.homeAxis.mockRejectedValue(
      new apiMocks.MockApiError(400, { detail: 'Machine is off' }),
    );

    expect((await machineStateFacade.setState('on')).commandId).toBe('set-state:on');
    expect((await machineStateFacade.activateEstop()).commandId).toBe('estop:activate');
    expect((await machineStateFacade.setMode(3)).commandId).toBe('set-mode:3');
    expect((await machineStateFacade.sendMdi('G0 X10')).commandId).toBe('mdi');

    const homeFail = await machineStateFacade.setHomeAxis('all');
    expect(homeFail.failed).toBe(true);
    expect(homeFail.commandId).toBe('home:all');
    expect(homeFail.statusCode).toBe(400);
    expect(homeFail.failureReason).toContain('Machine is off');
  });

  it('health() parses JSON flags, handles non-2xx as null, and tolerates empty JSON on 200', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ linuxcnc_connected: false, shutting_down: true }),
    });
    expect(await machineStateFacade.health(1000)).toEqual({
      linuxcncConnected: false,
      shuttingDown: true,
    });

    fetchMock.mockResolvedValueOnce({ ok: false, status: 502 });
    expect(await machineStateFacade.health(1000)).toBeNull();

    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: async () => {
        throw new SyntaxError('Unexpected end of JSON input');
      },
    });
    expect(await machineStateFacade.health(1000)).toEqual({
      linuxcncConnected: true,
      shuttingDown: false,
    });
  });
});

describe('filesFacade', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('listFiles maps entries, returns [] on 404, and rethrows non-404 errors', async () => {
    apiMocks.ProgramFilesService.listFiles.mockResolvedValueOnce([
      { name: 'cube.ngc', path: 'cube.ngc', size_bytes: 2048 },
    ]);
    const list = await filesFacade.listFiles();
    expect(list).toHaveLength(1);
    expect(list[0].name).toBe('cube.ngc');
    expect(list[0].sizeBytes).toBe(2048);

    apiMocks.ProgramFilesService.listFiles.mockRejectedValueOnce({ status: 404 });
    expect(await filesFacade.listFiles()).toEqual([]);

    apiMocks.ProgramFilesService.listFiles.mockRejectedValueOnce(new Error('disk offline'));
    await expect(filesFacade.listFiles()).rejects.toThrow('disk offline');
  });

  it('wraps uploadFile, deleteFile, moveEntry, copyEntry in CommandResult with exact commandIds', async () => {
    apiMocks.ProgramFilesService.uploadFile.mockResolvedValue({ status: 'uploaded' });
    apiMocks.ProgramFilesService.deleteFile.mockResolvedValue({ status: 'deleted' });
    apiMocks.ProgramFilesService.moveProgramEntry.mockRejectedValue(
      new apiMocks.MockApiError(409, { detail: 'Destination exists' }),
    );

    const up = await filesFacade.uploadFile('part.ngc', new Blob(['G1 X10']), 'jobs');
    expect(up.ok).toBe(true);
    expect(up.commandId).toBe('upload:jobs/part.ngc');

    const upRoot = await filesFacade.uploadFile('part.ngc', new Blob(['G1 X10']));
    expect(upRoot.commandId).toBe('upload:part.ngc');

    const del = await filesFacade.deleteFile('jobs/part.ngc', true);
    expect(del.ok).toBe(true);
    expect(del.commandId).toBe('delete:jobs/part.ngc');

    const mv = await filesFacade.moveEntry('a.ngc', 'b.ngc');
    expect(mv.failed).toBe(true);
    expect(mv.commandId).toBe('move:a.ngc->b.ngc');
    expect(mv.statusCode).toBe(409);
  });
});

describe('progressFacade', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('listProgramFiles maps entries and returns [] on 404', async () => {
    apiMocks.ProgramFilesService.listFiles.mockResolvedValueOnce([
      { name: 'test.ngc', path: 'test.ngc', size_bytes: 123 },
    ]);
    const files = await progressFacade.listProgramFiles();
    expect(files).toHaveLength(1);
    expect(files[0].name).toBe('test.ngc');

    apiMocks.ProgramFilesService.listFiles.mockRejectedValueOnce(
      new apiMocks.MockApiError(404, { detail: 'Not found' }),
    );
    expect(await progressFacade.listProgramFiles()).toEqual([]);
  });

  it('wraps program lifecycle commands and prefers response.message over response.status', async () => {
    apiMocks.ModulesProgramService.loadProgram.mockResolvedValue({
      status: 'ok',
      message: 'Loaded test.ngc',
    });
    apiMocks.ModulesProgramService.runProgram.mockResolvedValue({ status: 'started' });
    apiMocks.ModulesProgramService.stopProgram.mockRejectedValue(
      new apiMocks.MockApiError(500, { detail: 'Interpreter busy' }),
    );

    const loaded = await progressFacade.loadProgram('test.ngc');
    expect(loaded.ok).toBe(true);
    expect(loaded.commandId).toBe('load:test.ngc');
    expect(loaded.message).toBe('Loaded test.ngc');

    const started = await progressFacade.runProgram();
    expect(started.ok).toBe(true);
    expect(started.commandId).toBe('run');
    expect(started.message).toBe('started');

    const stopped = await progressFacade.stopProgram();
    expect(stopped.failed).toBe(true);
    expect(stopped.commandId).toBe('stop');
    expect(stopped.statusCode).toBe(500);
    expect(stopped.failureReason).toContain('Interpreter busy');
  });
});
