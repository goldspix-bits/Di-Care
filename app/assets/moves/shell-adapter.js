import { cancelReservation, holdLot, liftStockHold, readAvailability, readDayPlan, readSetAside, readShipments, receiveShipment, reserveStock, sendShipment, settleShipment, } from "../generated/client.js";
import { mountMoves } from "./moves.js";
export function mountMovesFromShell(root, options) {
    const controller = new AbortController();
    const { signal } = controller;
    const { csrf, can, me } = options;
    const signed = (input) => ({ ...input, csrf: csrf(), signal });
    const unmount = mountMoves(root, {
        me,
        can,
        readStock: () => readAvailability({ signal }),
        readBoard: () => readShipments({ signal }),
        readAside: () => readSetAside({ signal }),
        readPlan: (input) => readDayPlan({ ...input, signal }),
        send: (input) => sendShipment(signed(input)),
        receive: (input) => receiveShipment(signed(input)),
        settle: (input) => settleShipment(signed(input)),
        reserve: (input) => reserveStock(signed(input)),
        cancel: (input) => cancelReservation(signed(input)),
        hold: (input) => holdLot(signed(input)),
        lift: (input) => liftStockHold(signed(input)),
    });
    return () => {
        controller.abort();
        unmount();
    };
}
