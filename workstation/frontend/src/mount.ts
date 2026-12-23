// right handed axis flips for each board mount orientation
export const mounts = [
  "+Z Up",
  "+Z Up (90°)",
  "+Z Up (270°)",
  "+Y Up (0°)",
  "+Y Up (90°)",
  "+Y Up (180°)",
  "+Y Up (270°)",
  "-Y Up",
] as const;
export type Mount = (typeof mounts)[number];
export const defaultMount: Mount = "+Y Up (90°)";

// only rotate xyz for display leave spike masks and voltages alone
export function enclosureRow(row: number[], mount: Mount): number[] {
  const [x, y, z, ...trace] = row;
  switch (mount) {
    case "+Z Up":
      return row;
    case "+Z Up (90°)":
      return [-y || 0, x, z, ...trace];
    case "+Z Up (270°)":
      return [y, -x || 0, z, ...trace];
    case "+Y Up (0°)":
      return [x, -z || 0, y, ...trace];
    case "+Y Up (90°)":
      return [z, x, y, ...trace];
    case "+Y Up (180°)":
      return [-x || 0, z, y, ...trace];
    case "+Y Up (270°)":
      return [-z || 0, -x || 0, y, ...trace];
    case "-Y Up":
      return [x, z, -y || 0, ...trace];
  }
}
