// Machineconfig facade. CRUD for profiles + machines (template
// generation). Wraps the generated ``ModulesMachineconfigService``.
// Every write returns a ``CommandResult`` so the store can route its
// failure log through ``reportCommandFailure``.
//
// Two things this facade used to wrap no longer exist on the
// backend: the compile / staged / confirm-flash deploy pipeline, and
// the later ``active/`` copy step (``GET /active`` + content,
// ``POST /deploy``) — a machine's config now lives directly under
// ``machine_config/machines/<name>/`` and is addressed by name
// (see ``MachineLifecycleService``). The corresponding wrapper
// functions were deleted rather than patched to call endpoints that
// no longer exist.

import { ModulesMachineconfigService, ApiError } from "../../generated/api/index";
import { CommandResult } from "../entities/common/CommandResult";
import { describeError, errorStatus } from "../core/error-format";
import type { FileEntry } from "../entities/files";
import { toFileListing } from "../mappers/filesMapper";

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function _commandResultFrom(
  promise: Promise<{ status?: string; message?: string } | void>,
  commandId: string,
): Promise<CommandResult> {
  try {
    const response = (await promise) as
      | { status?: string; message?: string }
      | undefined;
    return CommandResult.success({
      commandId,
      message: response?.status ?? "ok",
    });
  } catch (err: unknown) {
    return CommandResult.failure(describeError(err), {
      commandId,
      statusCode: errorStatus(err),
    });
  }
}

// --- Profiles CRUD ----------------------------------------------------

/** Every file/folder under ``profiles/`` (flat, ``parent`` links them). */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function listProfiles(): Promise<FileEntry[]> {
  const listing = await ModulesMachineconfigService.getProfilesTreeApiV1ModulesMachineconfigProfilesTreeGet();
  return toFileListing(listing?.entries);
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function readProfile(path: string) {
  return ModulesMachineconfigService.readProfileApiV1ModulesMachineconfigProfilesContentGet(
    path,
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function writeProfile(
  path: string,
  content: string,
): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.saveProfileApiV1ModulesMachineconfigProfilesContentPut(
      path,
      { content },
    ),
    `profile:${path}`,
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function createFolder(path: string): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.createFolderApiV1ModulesMachineconfigProfilesFolderPost({
      path,
    }),
    `folder:${path}`,
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function createFile(path: string): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.createFileApiV1ModulesMachineconfigProfilesFilePost({
      path,
    }),
    `file:${path}`,
  );
}

/**
 * Upload several files into ``directory``, one request each. A failed
 * file does not stop the rest; the result names every file that
 * failed (and why), or reports how many were uploaded.
 */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function _uploadEach(
  directory: string,
  files: File[],
  uploadOne: (path: string, file: File) => Promise<unknown>,
): Promise<CommandResult> {
  const commandId = `upload:${directory}`;
  const failures: string[] = [];
  let lastStatus: number | null = null;
  for (const file of files) {
    const path = [directory, file.name].filter(Boolean).join("/");
    try {
      await uploadOne(path, file);
    } catch (err: unknown) {
      failures.push(`${file.name}: ${describeError(err)}`);
      lastStatus = errorStatus(err);
    }
  }
  if (failures.length) {
    return CommandResult.failure(
      `${failures.length} of ${files.length} file(s) failed — ${failures.join("; ")}`,
      { commandId, statusCode: lastStatus },
    );
  }
  return CommandResult.success({ commandId, message: `Uploaded ${files.length} file(s)` });
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function uploadProfile(directory: string, files: File[]): Promise<CommandResult> {
  // ``Body_upload_profile...post.file`` is typed as ``string`` by the
  // codegen but ``request.ts::isBlob`` accepts ``File`` at runtime.
  return _uploadEach(directory, files, (path, file) =>
    ModulesMachineconfigService.uploadProfileApiV1ModulesMachineconfigProfilesUploadPost(
      path,
      { file: file as unknown as string },
    ),
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function renameProfile(
  source: string,
  destination: string,
): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.renameProfileApiV1ModulesMachineconfigProfilesRenamePut({
      source,
      destination,
    }),
    `rename:${source}->${destination}`,
  );
}

/** ``recursive``: also a folder with content (the UI asks first). */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function deleteProfile(path: string, recursive = false): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.deleteProfileApiV1ModulesMachineconfigProfilesEntryDelete(
      path,
      recursive,
    ),
    `delete-profile:${path}`,
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function copyProfile(source: string, destination: string): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.copyProfilesEntryApiV1ModulesMachineconfigProfilesCopyPost({
      source,
      destination,
    }),
    `copy:${source}->${destination}`,
  );
}

// --- Machines (template generation + CRUD) -----------------------------

export interface GenerateMachineParams {
  profile_path: string;
  target_folder?: string;
  confirm_override?: boolean;
}

export interface MachineExistsConflict {
  machine: string;
  existing: string[];
}

export interface GenerateMachineOutcome {
  result: CommandResult;
  /** Machine name on success (``null`` on failure). */
  machine: string | null;
  /** Structured 409 payload when the machine already exists. */
  existsConflict: MachineExistsConflict | null;
  /**
   * Why the generate failed, one line per problem — every diagnostic
   * of a 422 ``machine_invalid``, else the single error. Empty on
   * success and on the 409 conflict.
   */
  problems: string[];
}

interface MachineDiagnosticBody {
  code?: string;
  where?: string | null;
  message?: string;
}

/** One line per problem of a failed generate (see ``problems``). */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
function generateProblems(err: unknown): string[] {
  if (err instanceof ApiError && err.status === 422) {
    const detail = (err.body as { detail?: { kind?: string; diagnostics?: MachineDiagnosticBody[] } } | undefined)
      ?.detail;
    if (detail?.kind === "machine_invalid" && detail.diagnostics?.length) {
      return detail.diagnostics.map(
        (d) => `${d.code ?? "ERROR"}${d.where ? ` [${d.where}]` : ""}: ${d.message ?? ""}`,
      );
    }
  }
  return [describeError(err) || "Generate failed."];
}

/**
 * Generate the per-machine template set. Unlike the generic command
 * helpers this surfaces the structured 409 (machine already exists)
 * so the store / component can drive the "override?" confirm modal
 * instead of toasting an error.
 */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function generateMachine({
  profile_path,
  target_folder = "",
  confirm_override = false,
}: GenerateMachineParams): Promise<GenerateMachineOutcome> {
  try {
    const response = await ModulesMachineconfigService.generateMachineApiV1ModulesMachineconfigMachinesGeneratePost({
      profile_path,
      target_folder: target_folder || undefined,
      confirm_override,
    });
    return {
      result: CommandResult.success({
        commandId: `generate:${profile_path}`,
        message: response?.status ?? "ok",
      }),
      machine: response?.machine ?? null,
      existsConflict: null,
      problems: [],
    };
  } catch (err: unknown) {
    if (err instanceof ApiError && err.status === 409) {
      const detail = (err.body as { detail?: { kind?: string; machine?: string; existing?: string[] } } | undefined)
        ?.detail;
      if (detail?.kind === "machine_exists") {
        return {
          result: CommandResult.failure(describeError(err), {
            commandId: `generate:${profile_path}`,
            statusCode: err.status,
          }),
          machine: detail.machine ?? null,
          existsConflict: {
            machine: detail.machine ?? "",
            existing: detail.existing ?? [],
          },
          problems: [],
        };
      }
    }
    return {
      result: CommandResult.failure(describeError(err), {
        commandId: `generate:${profile_path}`,
        statusCode: errorStatus(err),
      }),
      machine: null,
      existsConflict: null,
      problems: generateProblems(err),
    };
  }
}

/** Every file/folder under ``machines/`` (flat, ``parent`` links them). */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function listMachines(): Promise<FileEntry[]> {
  const listing = await ModulesMachineconfigService.getMachinesTreeApiV1ModulesMachineconfigMachinesTreeGet();
  return toFileListing(listing?.entries);
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function readMachine(path: string) {
  return ModulesMachineconfigService.readMachineFileApiV1ModulesMachineconfigMachinesContentGet(path);
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function writeMachine(path: string, content: string): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.saveMachineFileApiV1ModulesMachineconfigMachinesContentPut(
      path,
      { content },
    ),
    `machine:${path}`,
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function createMachineFolder(path: string): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.createMachineFolderApiV1ModulesMachineconfigMachinesFolderPost({
      path,
    }),
    `machine-folder:${path}`,
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function createMachineFile(path: string): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.createMachineFileApiV1ModulesMachineconfigMachinesFilePost({
      path,
    }),
    `machine-file:${path}`,
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function uploadMachine(directory: string, files: File[]): Promise<CommandResult> {
  return _uploadEach(directory, files, (path, file) =>
    ModulesMachineconfigService.uploadMachineFileApiV1ModulesMachineconfigMachinesUploadPost(
      path,
      { file: file as unknown as string },
    ),
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function renameMachine(source: string, destination: string): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.renameMachineEntryApiV1ModulesMachineconfigMachinesRenamePut({
      source,
      destination,
    }),
    `machine-rename:${source}->${destination}`,
  );
}

/** ``recursive``: also a folder with content (the UI asks first). */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function deleteMachine(path: string, recursive = false): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.deleteMachineEntryApiV1ModulesMachineconfigMachinesEntryDelete(
      path,
      recursive,
    ),
    `delete-machine:${path}`,
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function copyMachine(source: string, destination: string): Promise<CommandResult> {
  return _commandResultFrom(
    ModulesMachineconfigService.copyMachinesEntryApiV1ModulesMachineconfigMachinesCopyPost({
      source,
      destination,
    }),
    `machine-copy:${source}->${destination}`,
  );
}

/**
 * Put ``config_<mcu>.txt`` / ``firmware.bin`` on the machine's Remora
 * board (``remora-upload`` on the system service). On success
 * ``message`` is the tool's output; 409 while LinuxCNC runs.
 */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function uploadToBoard(path: string): Promise<CommandResult> {
  const commandId = `board-upload:${path}`;
  try {
    const response = await ModulesMachineconfigService.uploadMachineFileToBoard({ path });
    return CommandResult.success({ commandId, message: response.message });
  } catch (err: unknown) {
    return CommandResult.failure(describeError(err), { commandId, statusCode: errorStatus(err) });
  }
}

/** One M-code program's text (``machine_config/m_codes/<name>``). */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function readMCode(name: string): Promise<string> {
  return (await ModulesMachineconfigService.readMCode(name))?.content ?? "";
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function writeMCode(name: string, content: string): Promise<CommandResult> {
  return _commandResultFrom(ModulesMachineconfigService.writeMCode(name, { content }), `mcode:${name}`);
}

export const machineconfigFacade = Object.freeze({
  listProfiles,
  readMCode,
  writeMCode,
  readProfile,
  writeProfile,
  createFolder,
  createFile,
  uploadProfile,
  renameProfile,
  copyProfile,
  deleteProfile,
  generateMachine,
  listMachines,
  readMachine,
  writeMachine,
  createMachineFolder,
  createMachineFile,
  uploadMachine,
  renameMachine,
  copyMachine,
  deleteMachine,
  uploadToBoard,
});

export default machineconfigFacade;
