import {
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { isMobile } from "react-device-detect";
import { useTranslation } from "react-i18next";
import { LuRoute, LuUserPen } from "react-icons/lu";
import { Link, useNavigate } from "react-router-dom";
import useSWR from "swr";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import TellMe from "@/components/messages/TellMe";
import NamePicker from "@/components/names/NamePicker";
import PersonPicture from "@/components/names/PersonPicture";
import ChangeName from "@/components/people/ChangeName";
import PeopleList from "@/components/people/PeopleList";
import PeopleStrip from "@/components/people/PeopleStrip";
import PickBar from "@/components/people/PickBar";
import RecognitionOffer from "@/components/people/RecognitionOffer";
import RecognizedNote from "@/components/people/RecognizedNote";
import SightingDetails from "@/components/people/SightingDetails";
import SightingGrid, {
  SightingSkeleton,
} from "@/components/people/SightingGrid";
import Suggestions from "@/components/people/Suggestions";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerTitle } from "@/components/ui/drawer";
import {
  Popover,
  PopoverAnchor,
  PopoverContent,
} from "@/components/ui/popover";
import { useAllowedCameras } from "@/hooks/use-allowed-cameras";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { useMediaQuery } from "@/hooks/use-media-query";
import {
  type KnownName,
  useChangeName,
  useCheckName,
  useGiveName,
  useKnownNames,
} from "@/hooks/use-names";
import { linkToPaths } from "@/hooks/use-paths-address";
import {
  useAcquaintance,
  useAnswers,
  useIsComparing,
  useRecognitionNews,
  useRecognitionState,
  useSuggestions,
} from "@/hooks/use-recognition";
import {
  useRecognizedCount,
  useSightings,
  useStrangerCount,
} from "@/hooks/use-sightings";
import { useTimeText } from "@/hooks/use-time-text";
import { makeRule } from "@/lib/messages/rules";
import { kindOf } from "@/lib/paths/kinds";
import { linkToPerson, tileIdOf, type Who } from "@/lib/people";
import { cn } from "@/lib/utils";
import type { FrigateConfig } from "@/types/frigateConfig";
import { COLUMN, SCROLLER } from "./columns";
import RecognizedGroup from "./RecognizedGroup";
import SuggestedGroup from "./SuggestedGroup";

/** From there on, the list is next to the pictures. */
const WIDE = "(min-width: 768px)";

/** Up to there, nothing else fits below a picture. */
const SHORT = "(max-height: 500px)";

/** As many as the server names at once. */
const MAX_NAMED = 1000;

/** How many suggestions there are at first, so that the pictures aren't far below. */
const SUGGESTIONS = 3;
const SUGGESTIONS_ON_PHONES = 2;

/** How long those that got a name take to disappear, in milliseconds. */
const FADE = 150;

/** How long the pictures wait for what's above them, in milliseconds. */
const MAX_SETTLING = 1500;

const NONE: ReadonlySet<string> = new Set();

type PeopleViewProps = {
  who: Who;
  /** One of those who are suggested as the same person, to see all of them. */
  suggestedId: string | null;
  /** Whether to go through those who got the name by themselves. */
  isChecking: boolean;
};

/** Who was seen, and giving names to those who have none. */
export default function PeopleView({
  who,
  suggestedId,
  isChecking,
}: PeopleViewProps) {
  const { t } = useTranslation(["views/people", "components/names", "common"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const navigate = useNavigate();
  const isAdmin = useIsAdmin();
  const cameras = useAllowedCameras();
  const isWide = useMediaQuery(WIDE);
  const isOnComputer = isWide && !isMobile;
  const isShort = useMediaQuery(SHORT);
  const isBeside = isWide && (isShort || !isOnComputer);
  const { label, name } = who;
  const known = useKnownNames("all");
  const people = known.names;
  const isComparing = useIsComparing();
  const person = people.find(
    (other) => other.name === name && kindOf(other.label) === kindOf(label),
  );
  const strangers = useStrangerCount();
  const isPerson = kindOf(label) === "people";

  const [openedId, setOpenedId] = useState<string | null>(null);
  const [picked, setPicked] = useState<string[] | null>(null);
  const [leaving, setLeaving] = useState(NONE);
  const [isDragging, setIsDragging] = useState(false);
  /** Whether everything above the pictures is there. Later, it would push them away. */
  const [isSettled, setIsSettled] = useState(false);
  const isCheckingNames = isChecking && isAdmin;
  const hasGroup = !!suggestedId || isCheckingNames;
  const isBusy = !!(openedId || picked || isDragging || hasGroup);

  const { sightings, total, isLoading, hasFailed, hasMore, ...list } =
    useSightings(label, name, isBusy);
  const { isFresh, more, refresh, remove } = list;

  // it's about somebody else now

  const [lastWho, setLastWho] = useState(who);

  if (lastWho.name !== name || lastWho.label !== label) {
    setLastWho(who);
    setOpenedId(null);
    setPicked(null);
    setLeaving(NONE);
    setIsDragging(false);
    setIsSettled(false);
  }

  // who may be the same person

  const recognition = useRecognitionState();
  const suggestions = useSuggestions(recognition);
  const hasNote = isAdmin && isPerson && !!name;
  const recognizedCount = useRecognizedCount(hasNote ? who : null);
  const acquaintance = useAcquaintance(hasNote ? name : "");

  if (
    !isSettled &&
    !known.isLoading &&
    [config, recognition, suggestions, recognizedCount, acquaintance].every(
      (answer) => answer !== undefined,
    )
  ) {
    setIsSettled(true);
  }

  useEffect(() => {
    const timer = window.setTimeout(() => setIsSettled(true), MAX_SETTLING);
    return () => window.clearTimeout(timer);
  }, [label, name]);

  const closeGroup = () => {
    if (window.history.state?.idx > 0) {
      navigate(-1);
    } else {
      navigate(linkToPerson(who), { replace: true });
    }
  };

  useRecognitionNews(isFresh, () => {
    known.retry();
    refresh();
  });

  // one after the other

  const index = sightings.findIndex(({ id }) => id === openedId);
  const opened = index === -1 ? null : sightings[index];
  const open = useCallback((id: string) => {
    setOpenedId(id);
    document.getElementById(tileIdOf(id))?.scrollIntoView({ block: "nearest" });
  }, []);
  const stepTo = (index: number) => {
    const next = sightings[index];

    if (!next) {
      return null;
    }

    return () => {
      open(next.id);

      if (hasMore && index + 1 === sightings.length) {
        more();
      }
    };
  };

  // giving a name

  // it would be on top of the picture that's open otherwise
  const position = isOnComputer ? "bottom-left" : "top-center";
  const giveName = useGiveName();
  const checkName = useCheckName();
  const { setPicture } = useChangeName(position);
  const { refuse, ignore } = useAnswers({ position });
  const takeOut = (ids: string[], then?: () => void) => {
    setLeaving(new Set(ids));
    window.setTimeout(() => {
      remove(new Set(ids));
      setLeaving(NONE);
      then?.();
    }, FADE);
  };
  const nameThem = async (ids: string[], newName: string) => {
    const isDone = await giveName(ids, newName, {
      shown: name,
      onUndone: () => refresh(),
      position,
    });

    if (isDone) {
      takeOut(ids);
    }

    return isDone;
  };
  const nameOpened = async (newName: string) => {
    // whoever gives names has more to do
    const next = name ? null : (sightings[index + 1] ?? sightings[index - 1]);
    const isDone = await nameThem([openedId!], newName);

    if (isDone) {
      setOpenedId(next?.id ?? null);
    }

    return isDone;
  };
  const confirmOpened = async () => {
    const isDone = await checkName(name, [opened!], {
      onUndone: () => refresh(),
      position,
    });

    if (isDone) {
      refresh();
    }

    return isDone;
  };
  const nameGroup = async (
    ids: string[],
    newName: string,
    others: string[] = [],
  ) => {
    const isDone = await giveName(ids, newName, {
      shown: "",
      others,
      onUndone: () => refresh(),
      position,
    });

    if (isDone && name) {
      // that's their page
      refresh();
    } else if (isDone) {
      // some of them may not have been on the page yet
      takeOut(ids, refresh);
    }

    return isDone;
  };

  // several at once

  const lastPicked = useRef<string | null>(null);
  const pick = useCallback(
    (id: string, isRange: boolean) => {
      const from = sightings.findIndex(({ id }) => id === lastPicked.current);
      const to = sightings.findIndex((sighting) => sighting.id === id);
      lastPicked.current = id;
      setOpenedId(null);
      setPicked((picked) => {
        const before = picked ?? [];

        if (isRange && from !== -1) {
          const range = sightings.slice(Math.min(from, to), Math.max(from, to));
          const all = [...before, ...range.map(({ id }) => id), id];
          return [...new Set(all)].slice(0, MAX_NAMED);
        }

        if (before.includes(id)) {
          return before.filter((other) => other !== id);
        }

        return before.length < MAX_NAMED ? [...before, id] : before;
      });
    },
    [sightings],
  );

  const isReady = isSettled && !isLoading;
  // the button for it should keep its place
  const hasSeveral = isReady
    ? sightings.length > 1
    : person
      ? person.count > 1
      : !name;
  const canPick = isAdmin && hasSeveral;
  let message: ReactNode = null;

  if (hasFailed) {
    message = (
      <Message title={t("message.failed")}>
        <Button size="sm" onClick={refresh}>
          {t("button.retry", { ns: "common" })}
        </Button>
      </Message>
    );
  } else if (name && !person && !known.isLoading && total === 0) {
    message = known.hasFailed ? null : (
      <Message
        title={t("message.unknown.title", { name })}
        text={t("message.unknown.text")}
      >
        <Button asChild size="sm">
          <Link to={linkToPerson(null)} replace>
            {t("message.unknown.button")}
          </Link>
        </Button>
      </Message>
    );
  } else if (!isLoading && sightings.length === 0 && !hasMore) {
    const isOff =
      !!config &&
      cameras.every((name) => !config.cameras[name]?.detect.enabled);

    message = name ? (
      <Message
        title={t("message.nothingLeft.title", { name })}
        text={t("message.nothingLeft.text")}
      />
    ) : isOff ? (
      <Message
        title={t("message.off.title")}
        text={isAdmin ? t("message.off.text") : undefined}
      >
        {isAdmin && (
          <Button asChild size="sm">
            <Link to="/settings?page=cameraDetect">
              {t("message.off.button")}
            </Link>
          </Button>
        )}
      </Message>
    ) : people.some(({ label }) => kindOf(label) === "people") ? (
      <Message
        title={t("message.allNamed.title")}
        text={t("message.allNamed.text")}
      />
    ) : (
      <Message
        title={t("message.nobodySeen.title")}
        text={t("message.nobodySeen.text")}
      />
    );
  }

  const hasCameras = cameras.length > 1;
  const details = opened && (
    <SightingDetails
      key={opened.id}
      sighting={opened}
      name={name}
      title={
        <h3 className="truncate text-base font-medium text-primary">
          {name ||
            t(isAdmin ? "title.person" : "nobody", {
              ns: isAdmin ? "components/names" : "views/people",
            })}
        </h3>
      }
      canName={isAdmin}
      hasFocus={isOnComputer}
      isWide={isBeside}
      onName={nameOpened}
      onConfirm={confirmOpened}
      onUsePicture={() => setPicture(opened.id, name)}
      onPrevious={stepTo(index - 1)}
      onNext={stepTo(index + 1)}
    />
  );

  return (
    <div className="flex min-h-0 flex-1 gap-4">
      {isWide && (
        <PeopleList
          className="w-64 shrink-0 lg:w-72"
          people={people}
          isLoading={known.isLoading}
          failure={known.hasFailed && <NamesFailed onRetry={known.retry} />}
          strangers={strangers}
          chosen={who}
          isDragging={isDragging}
          onDrop={(ids, name) => void nameThem(ids, name)}
        />
      )}
      {suggestedId ? (
        <SuggestedGroup
          key={suggestedId}
          id={suggestedId}
          who={who}
          suggestions={suggestions}
          people={people}
          hasCameras={hasCameras}
          onName={nameGroup}
          onRefuse={refuse}
          onClose={closeGroup}
        />
      ) : (
        isCheckingNames && (
          <RecognizedGroup
            key={name}
            who={who}
            person={person}
            hasCameras={hasCameras}
            position={position}
            onChanged={refresh}
            onClose={closeGroup}
          />
        )
      )}
      <div
        className={cn(
          COLUMN,
          // everything is still in its place afterwards
          hasGroup && "hidden",
        )}
      >
        {!isWide && (
          <PeopleStrip
            people={people}
            isLoading={known.isLoading}
            chosen={who}
          />
        )}
        {!isWide && known.hasFailed && <NamesFailed onRetry={known.retry} />}
        <header className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-2 pb-3">
          <div className="flex min-w-0 flex-1 basis-32 items-center gap-3">
            {person && (
              <PersonPicture
                key={person.picture}
                person={person}
                className="size-14"
              />
            )}
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1">
                <h2 className="min-w-0 truncate text-lg font-semibold leading-9 text-primary">
                  {name || t("nobody")}
                </h2>
                {isAdmin && person && (
                  <ChangeName
                    // its questions are about somebody else then
                    key={`${person.kind}/${person.name}`}
                    person={person}
                    people={people}
                    onChanged={(name) =>
                      navigate(linkToPerson({ label, name }), { replace: true })
                    }
                  />
                )}
              </div>
              <Summary
                person={person}
                total={isLoading || message ? null : total}
              />
            </div>
          </div>
          {/* with three of them, there's no room for icons on phones */}
          <div className="flex flex-wrap gap-2 empty:hidden max-sm:[&:has(>:nth-child(3))_svg]:hidden">
            {person?.camera && (
              <Button asChild size="sm" className="gap-2">
                <Link
                  to={linkToPaths({ camera: person.camera, names: [name] })}
                >
                  <LuRoute className="size-4" />
                  {t("menu.paths", { ns: "common" })}
                </Link>
              </Button>
            )}
            {person && isPerson && isComparing && (
              <TellMe
                className="bg-secondary hover:bg-secondary/80"
                rule={makeRule({ names: [name] })}
              />
            )}
            {canPick && (
              <Button
                size="sm"
                className="gap-2"
                disabled={!isReady}
                aria-pressed={!!picked}
                onClick={() => setPicked(picked ? null : [])}
              >
                <LuUserPen className="size-4" />
                {t("several.start", { ns: "components/names" })}
              </Button>
            )}
          </div>
          {!name && !message && (
            <p className="basis-full text-pretty text-sm text-muted-foreground">
              {!isAdmin
                ? t("person.viewer")
                : isOnComputer && people.length > 0
                  ? t("person.drag")
                  : t("person.choose")}
            </p>
          )}
          {hasNote && person && (
            <RecognizedNote
              who={who}
              count={recognizedCount}
              acquaintance={acquaintance}
            />
          )}
        </header>
        <div className={SCROLLER}>
          {isPerson && !name && (total > 0 || people.length > 0) && (
            <RecognitionOffer />
          )}
          {isPerson && suggestions && (
            <Suggestions
              key={name}
              who={who}
              people={people}
              recognition={recognition}
              suggestions={suggestions}
              count={isWide ? SUGGESTIONS : SUGGESTIONS_ON_PHONES}
              isPaused={isBusy}
              onName={nameGroup}
              onRefuse={refuse}
              onIgnore={ignore}
            />
          )}
          {!isSettled || (isLoading && !message) ? (
            <SightingSkeleton />
          ) : (
            (message ?? (
              <SightingGrid
                sightings={sightings}
                hasMore={hasMore}
                onMore={more}
                hasCameras={hasCameras}
                openedId={openedId}
                onOpen={open}
                picked={picked}
                onPick={isAdmin ? pick : null}
                leaving={leaving}
                onDrag={isAdmin && isWide ? setIsDragging : null}
              />
            ))
          )}
        </div>
        {picked && (
          <PickBar
            text={
              picked.length === 0
                ? t("several.hint", { ns: "components/names" })
                : t(
                    picked.length === MAX_NAMED
                      ? "several.tooMany"
                      : "several.chosen",
                    { ns: "components/names", count: picked.length },
                  )
            }
          >
            {picked.length > 0 && (
              <NamePicker
                ids={picked}
                label={label}
                name={name}
                giveName={nameThem}
                onNamed={() => setPicked(null)}
              >
                <Button size="sm" variant="select">
                  {t(isPerson ? "title.person" : "title.other", {
                    ns: "components/names",
                  })}
                </Button>
              </NamePicker>
            )}
            <Button size="sm" onClick={() => setPicked(null)}>
              {t("button.cancel", { ns: "common" })}
            </Button>
          </PickBar>
        )}
      </div>
      {isOnComputer ? (
        <DetailsPopover
          id={opened?.id ?? null}
          className={isBeside ? "w-[40rem]" : "w-80"}
          onClose={() => setOpenedId(null)}
        >
          {details}
        </DetailsPopover>
      ) : (
        <Drawer
          open={!!opened}
          onOpenChange={(isOpen) => !isOpen && setOpenedId(null)}
        >
          <DrawerContent aria-describedby={undefined}>
            <DrawerTitle className="sr-only">{name || t("nobody")}</DrawerTitle>
            <div className="p-4">{details}</div>
          </DrawerContent>
        </Drawer>
      )}
    </div>
  );
}

type SummaryProps = {
  person: KnownName | undefined;
  /** How many pictures there are, null if that's unknown or said elsewhere. */
  total: number | null;
};

/** How often somebody was seen, and when that was the last time. */
function Summary({ person, total }: SummaryProps) {
  const { t } = useTranslation(["views/people"]);
  const timeText = useTimeText();

  return (
    <p className="flex flex-wrap gap-x-4 text-sm tabular-nums text-muted-foreground">
      <span>
        {total === null ? "\u00a0" : t("person.count", { count: total })}
      </span>
      {person?.last_seen && (
        <span>
          {t("person.last", {
            day: timeText(person.last_seen, "day"),
            time: timeText(person.last_seen, "minute"),
          })}
          {person.camera && (
            <>
              {", "}
              <CameraNameLabel
                className="inline-block font-normal leading-normal smart-capitalize"
                camera={person.camera}
              />
            </>
          )}
        </span>
      )}
    </p>
  );
}

function NamesFailed({ onRetry }: { onRetry: () => void }) {
  const { t } = useTranslation(["views/people", "common"]);

  return (
    <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 pb-3 md:px-2">
      <p className="text-sm text-primary" role="alert">
        {t("message.namesFailed")}
      </p>
      <Button size="sm" onClick={onRetry}>
        {t("button.retry", { ns: "common" })}
      </Button>
    </div>
  );
}

type MessageProps = { title: string; text?: string; children?: ReactNode };

/** What there is instead of pictures. */
function Message({ title, text, children }: MessageProps) {
  return (
    <div className="mx-auto flex max-w-sm flex-col items-center gap-3 py-12 text-center">
      <p className="font-medium text-primary">{title}</p>
      {text && (
        <p className="text-pretty text-sm text-muted-foreground">{text}</p>
      )}
      {children}
    </div>
  );
}

type DetailsPopoverProps = {
  /** Of the sighting that it's next to, null if it's closed. */
  id: string | null;
  className: string;
  onClose: () => void;
  children: ReactNode;
};

/** Stays open while somebody goes from one picture to another. */
function DetailsPopover({
  id,
  className,
  onClose,
  children,
}: DetailsPopoverProps) {
  const lastPlace = useRef(new DOMRect());
  const anchor = useMemo(
    () => ({
      current: {
        // the picture may be gone already, or not there yet
        getBoundingClientRect: () => {
          const tile = id && document.getElementById(tileIdOf(id));
          lastPlace.current = tile
            ? tile.getBoundingClientRect()
            : lastPlace.current;
          return lastPlace.current;
        },
      },
    }),
    [id],
  );

  return (
    <Popover open={!!id} onOpenChange={(isOpen) => !isOpen && onClose()}>
      <PopoverAnchor virtualRef={anchor} />
      <PopoverContent
        className={className}
        side="right"
        sideOffset={12}
        updatePositionStrategy="always"
        onInteractOutside={(event) => {
          // another picture takes its place
          if ((event.target as Element).closest("[id^=sighting-]")) {
            event.preventDefault();
          }
        }}
      >
        {children}
      </PopoverContent>
    </Popover>
  );
}
