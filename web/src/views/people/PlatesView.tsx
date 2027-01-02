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
import { LuSearch, LuX } from "react-icons/lu";
import { Link, useNavigate } from "react-router-dom";
import useSWR, { useSWRConfig } from "swr";
import ToggleChips from "@/components/input/ToggleChips";
import TellMe from "@/components/messages/TellMe";
import DetailsPopover from "@/components/people/DetailsPopover";
import PageMessage from "@/components/people/PageMessage";
import PeopleList from "@/components/people/PeopleList";
import PeopleStrip from "@/components/people/PeopleStrip";
import SightingDetails from "@/components/people/SightingDetails";
import PlateField from "@/components/plates/PlateField";
import PlateRow from "@/components/plates/PlateRow";
import PlatesOffer from "@/components/plates/PlatesOffer";
import PlateText from "@/components/plates/PlateText";
import RegularPlates from "@/components/plates/RegularPlates";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerTitle } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useAllowedCameras } from "@/hooks/use-allowed-cameras";
import { useMediaQuery } from "@/hooks/use-media-query";
import { useChangeName, useGiveName, useKnownNames } from "@/hooks/use-names";
import {
  useChangePlates,
  usePlateSightings,
  usePlatesState,
} from "@/hooks/use-plates";
import { useStrangerCount } from "@/hooks/use-sightings";
import { useTimeText } from "@/hooks/use-time-text";
import { makeRule } from "@/lib/messages/rules";
import { linkToPlates, tileIdOf } from "@/lib/people";
import { getVehicles } from "@/lib/plates";
import { cn } from "@/lib/utils";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { PlateSighting } from "@/types/plates";
import { COLUMN, SCROLLER } from "./columns";

/** From there on, the list of names is next to it. */
const WIDE = "(min-width: 768px)";

/** Up to there, nothing else fits below a picture. */
const SHORT = "(max-height: 500px)";

/** How long somebody has to stop typing before it's searched for, in milliseconds. */
const TYPING = 300;

const ROWS =
  "-mx-2 md:-mx-1 grid grid-cols-[repeat(auto-fill,minmax(min(100%,20rem),1fr))] gap-x-4";

type PlatesViewProps = {
  /** Only plates that contain this. */
  search: string;
};

/** Which vehicles came by, by their license plates. For admins. */
export default function PlatesView({ search }: PlatesViewProps) {
  const { t } = useTranslation(["views/plates", "common"]);
  const isWide = useMediaQuery(WIDE);
  const isOnComputer = isWide && !isMobile;
  const isShort = useMediaQuery(SHORT);
  const isBeside = isWide && (isShort || !isOnComputer);
  const cameras = useAllowedCameras();
  const known = useKnownNames("all");
  const strangers = useStrangerCount(isWide);
  const state = usePlatesState();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const vehicles = useMemo(() => getVehicles(config), [config]);
  const [isUnsure, setIsUnsure] = useState(false);
  const [openedId, setOpenedId] = useState<string | null>(null);

  const { sightings, isLoading, hasFailed, hasMore, more, refresh } =
    usePlateSightings(search, isUnsure, !!openedId);

  // what's read in the meantime shows up at once
  const waiting = state?.waiting;
  useEffect(() => {
    if (!openedId) {
      refresh();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [waiting]);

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

  // what somebody can say about a vehicle

  const position = isOnComputer ? "bottom-left" : "top-center";
  const giveName = useGiveName();
  const { setPicture } = useChangeName(position);
  const { correct } = useChangePlates();
  const nameOpened = async (sighting: PlateSighting, name: string) => {
    const isDone = await giveName([sighting.id], name, {
      shown: sighting.name ?? "",
      onUndone: refresh,
      position,
    });

    if (isDone) {
      // everything else with this plate has the name now as well
      refresh();
    }

    return isDone;
  };

  const { mutate } = useSWRConfig();
  const retry = () => {
    void mutate("plates");
    refresh();
  };
  const isOff = state?.enabled === false;
  let message: ReactNode = null;

  if (hasFailed || state === null) {
    message = (
      <PageMessage title={t("nothing.failed")}>
        <Button size="sm" onClick={retry}>
          {t("button.retry", { ns: "common" })}
        </Button>
      </PageMessage>
    );
  } else if (!isLoading && state && sightings.length === 0) {
    message = search ? (
      <PageMessage
        title={t("nothing.found.title", { search: search.toUpperCase() })}
        text={t("nothing.found.text")}
      >
        <Button asChild size="sm">
          <Link to={linkToPlates()} replace>
            {t("nothing.found.button")}
          </Link>
        </Button>
      </PageMessage>
    ) : isUnsure ? (
      <PageMessage
        title={t("nothing.unsure.title")}
        text={t("nothing.unsure.text")}
      />
    ) : !state.available ? (
      <PageMessage title={t("unavailable")} />
    ) : isOff ? null : (
      <PageMessage
        title={t("nothing.yet.title")}
        text={t("nothing.yet.text")}
      />
    );
  }

  const isEmpty = !isLoading && sightings.length === 0;
  const details = opened && (
    <SightingDetails
      key={opened.id}
      sighting={opened}
      name={opened.name ?? ""}
      title={
        <h3 className="min-w-0 text-base font-medium text-primary">
          <PlateText className="block truncate text-lg">
            {opened.plate}
          </PlateText>
          {opened.name && <span className="block truncate">{opened.name}</span>}
        </h3>
      }
      canName
      // it may be about the plate just as well
      hasFocus={false}
      isWide={isBeside}
      onName={(name) => nameOpened(opened, name)}
      onConfirm={() => nameOpened(opened, opened.name!)}
      onUsePicture={() => setPicture(opened.id, opened.name!)}
      onPrevious={stepTo(index - 1)}
      onNext={stepTo(index + 1)}
    >
      <PlateField
        // it starts anew once it says something else
        key={opened.plate}
        sighting={opened}
        onCorrect={async (plate) => {
          const isDone = await correct(opened.id, plate);

          if (isDone) {
            refresh();
          }

          return isDone;
        }}
      />
    </SightingDetails>
  );

  return (
    <div className="flex min-h-0 flex-1 gap-4">
      {isWide && (
        <PeopleList
          className="w-64 shrink-0 lg:w-72"
          people={known.names}
          isLoading={known.isLoading}
          failure={null}
          strangers={strangers}
          chosen="plates"
          isDragging={false}
          onDrop={() => undefined}
        />
      )}
      <div className={COLUMN}>
        {!isWide && (
          <PeopleStrip
            people={known.names}
            isLoading={known.isLoading}
            chosen="plates"
          />
        )}
        <header className="flex shrink-0 flex-col gap-2 pb-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-semibold leading-9 text-primary">
              {t("title")}
            </h2>
            {!isOff && vehicles.length > 0 && (
              <TellMe
                about="strange_car"
                className="bg-secondary hover:bg-secondary/80"
                rule={makeRule({ objects: vehicles, strangers: true })}
              />
            )}
          </div>
          {/* it stays while somebody types, whatever is found */}
          {(!isEmpty || search || isUnsure) && (
            <div className="flex flex-wrap items-center gap-2">
              <Search search={search} />
              <ToggleChips
                label={t("search.unsure")}
                options={[{ value: "unsure", text: t("search.unsure") }]}
                chosen={isUnsure ? ["unsure"] : []}
                onChange={(chosen) => setIsUnsure(chosen.length > 0)}
              />
            </div>
          )}
        </header>
        <div className={SCROLLER}>
          {isOff && state.available && <PlatesOffer />}
          {!search && !isUnsure && !isEmpty && (
            <RegularPlates isPaused={!!openedId} onNamed={refresh} />
          )}
          {message ??
            (isLoading || !state ? (
              <PlatesSkeleton />
            ) : (
              <PlatesList
                sightings={sightings}
                hasCameras={cameras.length > 1}
                openedId={openedId}
                onOpen={open}
                hasMore={hasMore}
                onMore={more}
              />
            ))}
        </div>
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
            <DrawerTitle className="sr-only">{t("title")}</DrawerTitle>
            <div className="p-4">{details}</div>
          </DrawerContent>
        </Drawer>
      )}
    </div>
  );
}

/** The field for a part of a plate. What's searched for is in the address. */
function Search({ search }: { search: string }) {
  const { t } = useTranslation(["views/plates"]);
  const navigate = useNavigate();
  const [text, setText] = useState(search);
  const [lastSearch, setLastSearch] = useState(search);
  const timer = useRef<number>(undefined);

  // somebody has followed a link to another one
  if (search !== lastSearch) {
    setLastSearch(search);

    if (search !== text.trim()) {
      setText(search);
    }
  }

  useEffect(() => () => window.clearTimeout(timer.current), []);

  const change = (text: string, delay = TYPING) => {
    setText(text);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(
      () => navigate(linkToPlates(text.trim()), { replace: true }),
      delay,
    );
  };

  return (
    <div className="relative min-w-0 flex-1 basis-48 sm:max-w-xs">
      <LuSearch
        className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
        aria-hidden
      />
      <Input
        className="h-10 px-9 text-base md:text-sm"
        // without the browser's own button next to ours
        type="text"
        inputMode="search"
        value={text}
        maxLength={20}
        autoComplete="off"
        autoCapitalize="characters"
        spellCheck={false}
        placeholder={t("search.placeholder")}
        aria-label={t("search.label")}
        onChange={(event) => change(event.target.value)}
      />
      {text && (
        <button
          type="button"
          className="absolute right-0 top-0 flex size-10 items-center justify-center rounded-md text-muted-foreground outline-none focus-visible:ring-2 focus-visible:ring-selected [@media(hover:hover)]:hover:text-primary"
          aria-label={t("search.clear")}
          title={t("search.clear")}
          onClick={() => change("", 0)}
        >
          <LuX className="size-4" aria-hidden />
        </button>
      )}
    </div>
  );
}

type PlatesListProps = {
  /** The newest first. */
  sightings: PlateSighting[];
  hasCameras: boolean;
  openedId: string | null;
  onOpen: (id: string) => void;
  hasMore: boolean;
  onMore: () => void;
};

/** The vehicles, day by day. */
function PlatesList({
  sightings,
  hasCameras,
  openedId,
  onOpen,
  hasMore,
  onMore,
}: PlatesListProps) {
  const { t } = useTranslation(["views/plates"]);
  const timeText = useTimeText();
  const days = new Map<string, PlateSighting[]>();

  for (const sighting of sightings) {
    const day = timeText(sighting.start_time, "day");
    days.set(day, [...(days.get(day) ?? []), sighting]);
  }

  return (
    <div
      className="flex flex-col gap-4 pb-4"
      role="group"
      aria-label={t("list")}
    >
      {[...days].map(([day, sightings]) => (
        <section key={day}>
          <h3 className="sticky top-0 z-10 bg-background py-1 text-sm font-medium text-primary">
            {day}
          </h3>
          <ul className={ROWS}>
            {sightings.map((sighting) => (
              <PlateRow
                key={sighting.id}
                sighting={sighting}
                hasCamera={hasCameras}
                isOpened={sighting.id === openedId}
                onOpen={onOpen}
              />
            ))}
          </ul>
        </section>
      ))}
      {hasMore && (
        <Button size="sm" className="self-start" onClick={onMore}>
          {t("more")}
        </Button>
      )}
    </div>
  );
}

function PlatesSkeleton() {
  return (
    <div className={cn(ROWS, "max-h-full overflow-hidden")} aria-hidden>
      {Array.from({ length: 9 }, (_, i) => (
        <div key={i} className="flex items-center gap-3 p-2">
          <Skeleton className="size-16 shrink-0 rounded-lg" />
          <div className="flex flex-1 flex-col gap-2">
            <Skeleton className="h-5 w-32" />
            <Skeleton className="h-3 w-24" />
          </div>
        </div>
      ))}
    </div>
  );
}
