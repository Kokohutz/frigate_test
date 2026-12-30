import { type DragEvent, type ReactNode, useRef, useState } from "react";
import { cn } from "@/lib/utils";

type FileDropProps = {
  accept: string;
  className?: string;
  /** Gets a function that lets the user choose a file. */
  children: (choose: () => void, isOver: boolean) => ReactNode;
  onFile: (file: File) => void;
};

/** A place where files can be dropped, or chosen. */
export default function FileDrop({
  accept,
  className,
  children,
  onFile,
}: FileDropProps) {
  const input = useRef<HTMLInputElement>(null);
  // counts the elements in it, since entering one means to leave another
  const depth = useRef(0);
  const [isOver, setIsOver] = useState(false);

  const enter = (event: DragEvent, by: 1 | -1) => {
    event.preventDefault();
    depth.current += by;
    setIsOver(depth.current > 0);
  };

  return (
    <div
      className={cn(className)}
      onDragEnter={(event) => enter(event, 1)}
      onDragLeave={(event) => enter(event, -1)}
      onDragOver={(event) => event.preventDefault()}
      onDrop={(event) => {
        event.preventDefault();
        depth.current = 0;
        setIsOver(false);
        const file = event.dataTransfer.files.item(0);

        if (file) {
          onFile(file);
        }
      }}
    >
      <input
        ref={input}
        type="file"
        accept={accept}
        className="hidden"
        onChange={({ target }) => {
          const file = target.files?.item(0);
          // the same one can be chosen again
          target.value = "";

          if (file) {
            onFile(file);
          }
        }}
      />
      {children(() => input.current?.click(), isOver)}
    </div>
  );
}
