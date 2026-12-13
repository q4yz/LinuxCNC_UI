// Files facade. UI-facing API for program file CRUD. Wraps the
// generated ``ProgramFilesService`` + ``ActivePrintWidget``-facing
// helpers.

import {
  ProgramFilesService,
} from "../../generated/api/index";
import type { FileThumbnailResponse } from "../../generated/api/models/FileThumbnailResponse";
import { CommandResult } from "../entities/common/CommandResult";
import { FileEntry } from "../entities/files/FileEntry";
import { toFileListing } from "../mappers/filesMapper";
import { describeError, errorStatus } from "../core/error-format";

/**
 * @returns {Promise<FileEntry[]>}
 */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function listFiles(): Promise<ReturnType<typeof toFileListing>> {
  try {
    const wire = await ProgramFilesService.listFiles();
    return toFileListing(Array.isArray(wire) ? wire : []);
  } catch (err: unknown) {
    if (err && typeof err === "object") {
      const status = (err as { status?: unknown }).status;
      if (status === 404) return [];
    }
    throw err;
  }
}

/** Requests for a program's text still on their way, by name: the 3D
 * preview, the file manager and the editor asking at once share one. */
const inFlightReads = new Map<string, Promise<string>>();

/** Raw text of one program file (``text/plain``). Throws on failure (404
 * included). Concurrent calls for the same file share one request. */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function readFile(name: string): Promise<string> {
  const pending = inFlightReads.get(name);
  if (pending) return pending;
  const request = Promise.resolve(ProgramFilesService.readFile(name)).finally(() => inFlightReads.delete(name));
  inFlightReads.set(name, request);
  return request;
}

/** Largest program the text editor opens (characters). A sliced print
 * of 20-30 MB froze the browser in the editor; it still loads, previews
 * and prints. */
export const EDITOR_MAX_CHARS = 8 * 1024 * 1024;

/** A program's text for the editor: refused when it is too large to edit. */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function readFileForEditor(name: string): Promise<string> {
  const text = await readFile(name);
  if (text.length > EDITOR_MAX_CHARS) {
    const mb = (text.length / 1024 / 1024).toFixed(1);
    throw new Error(`${name} is too large to edit here (${mb} MB, the editor takes ${EDITOR_MAX_CHARS / 1024 / 1024} MB). It can still be loaded, previewed and printed.`);
  }
  return text;
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function _commandResultFrom(
  promise: Promise<unknown>,
  commandId: string,
): Promise<CommandResult> {
  try {
    await promise;
    return CommandResult.success({ commandId });
  } catch (err: unknown) {
    return CommandResult.failure(describeError(err), {
      commandId,
      statusCode: errorStatus(err),
    });
  }
}

/**
 * Upload `blob` (a ``File`` — its name is the stored file name) into
 * `directory` under nc_files ('' = top level). The generated type
 * declares ``file`` as ``string`` but multipart upload accepts
 * ``File`` / ``Blob`` at runtime, so the raw value is passed through.
 */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function uploadFile(name: string, blob: Blob, directory = ""): Promise<CommandResult> {
  return _commandResultFrom(
    ProgramFilesService.uploadFile({ file: blob as unknown as string, directory }),
    `upload:${directory ? `${directory}/` : ""}${name}`,
  );
}

/** ``recursive``: also a folder with content (the UI asks first). */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function deleteFile(path: string, recursive = false): Promise<CommandResult> {
  return _commandResultFrom(
    ProgramFilesService.deleteFile(path, recursive),
    `delete:${path}`,
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function createFolder(path: string): Promise<CommandResult> {
  return _commandResultFrom(ProgramFilesService.createProgramFolder({ path }), `folder:${path}`);
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function moveEntry(source: string, destination: string): Promise<CommandResult> {
  return _commandResultFrom(
    ProgramFilesService.moveProgramEntry({ source, destination }),
    `move:${source}->${destination}`,
  );
}

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function copyEntry(source: string, destination: string): Promise<CommandResult> {
  return _commandResultFrom(
    ProgramFilesService.copyProgramEntry({ source, destination }),
    `copy:${source}->${destination}`,
  );
}

/** A file's slicer-embedded thumbnail (``data_url`` null without one). */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
function thumbnail(name: string): Promise<FileThumbnailResponse> {
  return ProgramFilesService.getFileThumbnail(name);
}

/** Overwrite (or create) one program file with ``content``. */
// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
async function writeFile(name: string, content: string): Promise<CommandResult> {
  return _commandResultFrom(ProgramFilesService.writeFile(name, { content }), `write:${name}`);
}

export const filesFacade = Object.freeze({
  listFiles,
  writeFile,
  thumbnail,
  readFile,
  readFileForEditor,
  uploadFile,
  deleteFile,
  createFolder,
  moveEntry,
  copyEntry,
});

export default filesFacade;
