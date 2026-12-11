/** Passwords are never stored, only a salted scrypt hash that takes real time and memory to guess against. */
import { randomBytes, scrypt, type ScryptOptions, timingSafeEqual } from "node:crypto";

/** 2^17 is OWASP's recommended cost: 128 MB of memory for every guess. */
const LOG2_COST = 17;
const BLOCK = 8;
const KEY_BYTES = 32;

const derive = (password: string, salt: Buffer, log2Cost: number) =>
  new Promise<Buffer>((resolve, reject) => {
    const options: ScryptOptions = { N: 2 ** log2Cost, r: BLOCK, p: 1, maxmem: 256 * BLOCK * 2 ** log2Cost };
    // The same characters can be typed as different bytes on another keyboard. NFKC makes them one.
    scrypt(password.normalize("NFKC"), salt, KEY_BYTES, options, (err, key) => (err ? reject(err) : resolve(key)));
  });

export async function hashPassword(password: string, log2Cost = LOG2_COST): Promise<string> {
  const salt = randomBytes(16);
  const key = await derive(password, salt, log2Cost);
  return ["scrypt", log2Cost, salt.toString("base64url"), key.toString("base64url")].join("$");
}

export async function checkPassword(password: string, stored: string): Promise<boolean> {
  const [, log2Cost, salt, key] = stored.split("$");
  const found = await derive(password, Buffer.from(salt, "base64url"), Number(log2Cost));
  return timingSafeEqual(found, Buffer.from(key, "base64url"));
}
