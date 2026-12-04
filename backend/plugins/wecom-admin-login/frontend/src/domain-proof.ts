export interface DomainProof {
  host: string;
  filename: string;
  url: string;
}

const ownershipFilename = /^WW_verify_[\dA-Za-z]{8,64}\.txt$/u;
const ownershipFileMaxBytes = 512;

export function isOwnershipProofFile(file: File) {
  return (
    ownershipFilename.exec(file.name)?.[0] === file.name &&
    file.size > 0 &&
    file.size <= ownershipFileMaxBytes
  );
}

export function readPublishedDomainProof(value: unknown, host: string) {
  if (typeof value !== "object" || value === null) return undefined;
  const { host: publishedHost, filename, url } = value as Partial<DomainProof>;
  if (
    publishedHost !== host ||
    typeof filename !== "string" ||
    ownershipFilename.exec(filename)?.[0] !== filename ||
    url !== `https://${host}/${filename}`
  )
    return undefined;

  try {
    const destination = new URL(url);
    if (destination.hostname !== host || destination.href !== url) {
      return undefined;
    }
    return { host, filename, url } satisfies DomainProof;
  } catch {
    return undefined;
  }
}
